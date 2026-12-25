# -*- coding: utf-8 -*-
"""Cloudflare の無料トンネル（アカウント不要の Quick Tunnel）を準備・起動する。

- 部品(cloudflared)が PC に入っていればそれを使い、無ければ Cloudflare 公式の配布元から取得する。
  取得は QGIS とは別の作業として裏で行う。
  - Windows: Windows 標準の通信機能（職場のプロキシ設定をそのまま使う）で取得し、
    電子署名が Cloudflare, Inc. の正規のものか確かめる。
  - Mac / Linux: OS 標準の curl で取得し、Cloudflare が公開している SHA256 と一致するか確かめる。
- 起動した部品は QGIS の子プロセスで、共有を止めるか QGIS を閉じると止まる。
"""
import hashlib
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import json
import threading
import time
import urllib.parse
import urllib.request

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import QObject, QProcess, QTimer, pyqtSignal

APPROX_SIZE = 55 * 1024 * 1024
DOWNLOAD_PS = r"""
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try {
  Invoke-WebRequest -UseBasicParsing -UseDefaultCredentials -Uri $env:GCMS_URL -OutFile $env:GCMS_TMP
} catch { Write-Output ('DLFAIL ' + $_.Exception.Message); exit 1 }
Write-Output 'DONE'
"""
DOWNLOAD_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
RELEASE_API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def powershell_exe():
    """QGIS の中では PATH が変わっていることがあるので、Windows 標準の場所を直接指定する。"""
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    path = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return path if os.path.isfile(path) else "powershell.exe"


def tool_dir():
    return os.path.join(QgsApplication.qgisSettingsDirPath(), "gcham_map_share")


def tool_path():
    return os.path.join(tool_dir(), "cloudflared.exe" if IS_WIN else "cloudflared")


def asset_name():
    """この PC に合う Cloudflare 公式配布ファイルの名前（対応していなければ None）。"""
    m = platform.machine().lower()
    if IS_WIN:
        return "cloudflared-windows-amd64.exe"
    if IS_MAC:
        # Apple シリコンの Mac で QGIS をインテル版として動かしている場合は amd64 になり、それも動く
        return "cloudflared-darwin-%s.tgz" % ("arm64" if m in ("arm64", "aarch64") else "amd64")
    if sys.platform.startswith("linux"):
        if m in ("x86_64", "amd64"):
            return "cloudflared-linux-amd64"
        if m in ("aarch64", "arm64"):
            return "cloudflared-linux-arm64"
        if m.startswith("armv7") or m.startswith("armv6"):
            return "cloudflared-linux-arm"
        if m in ("i386", "i686", "x86"):
            return "cloudflared-linux-386"
    return None


def find_tool():
    """使える部品を探す：プラグインが用意したもの → PC に入っているもの（Homebrew・情報システム担当が導入したもの等）。"""
    if os.path.isfile(tool_path()):
        return tool_path()
    found = shutil.which("cloudflared")
    if found:
        return found
    if IS_WIN:
        cands = [os.path.join(os.environ.get(k, ""), "cloudflared", "cloudflared.exe")
                 for k in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)]
    else:
        cands = ["/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared", "/usr/bin/cloudflared"]
    for c in cands:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def curl_exe():
    return shutil.which("curl") or ("/usr/bin/curl" if os.path.isfile("/usr/bin/curl") else None)


def http_get(url, dest=None, headers=None, timeout=60):
    """Mac / Linux 用。OS 標準の curl（OS の証明書・プロキシ設定を使う）で取得し、使えなければ Python で取得する。
    dest を指定するとファイルに保存し、指定しなければ中身を返す。"""
    headers = dict(headers or {})
    headers.setdefault("User-Agent", "gcham-map-share")
    curl = curl_exe()
    if curl:
        cmd = [curl, "-fsSL", "--retry", "2", "--connect-timeout", "20"]
        for k, v in headers.items():
            cmd += ["-H", "%s: %s" % (k, v)]
        cmd += ["-o", dest if dest else "-", url]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=1800 if dest else timeout)
            if r.returncode == 0:
                return None if dest else r.stdout
        except Exception:
            pass
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if not dest:
            return r.read()
        with open(dest, "wb") as f:
            shutil.copyfileobj(r, f, 1024 * 1024)
    return None


def signature_ok(path):
    """Windows の電子署名が有効で、署名者が Cloudflare, Inc. かを確かめる。"""
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:GCMS_FILE; "
              "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=\"?Cloudflare, Inc\\.') "
              "{ 'OK' } else { 'NG ' + $s.Status }")
    env = dict(os.environ, GCMS_FILE=path)
    try:
        r = subprocess.run([powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, env=env, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() == "OK"
    except Exception:
        return False


def download_worker(tmp, done_signal):
    """裏の作業として動かす。結果は done_signal(結果, 詳細) で知らせる。"""
    try:
        env = dict(os.environ, GCMS_URL=DOWNLOAD_URL, GCMS_TMP=tmp)
        r = subprocess.run([powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", DOWNLOAD_PS],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                           timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "").strip()
        if not out.endswith("DONE") or not os.path.isfile(tmp) or os.path.getsize(tmp) < 1000000:
            done_signal.emit("dlfail", out[-200:])
            return
        if not signature_ok(tmp):
            os.remove(tmp)
            done_signal.emit("badsig", "")
            return
        done_signal.emit("ok", "")
    except Exception as e:  # noqa
        done_signal.emit("dlfail", str(e)[-200:])


def download_worker_posix(tmp, done_signal, info):
    """Mac / Linux 用。公式の最新版を取得し、公開されている SHA256 と一致するか確かめてから使う。"""
    try:
        name = asset_name()
        rel = json.loads(http_get(RELEASE_API, headers={"Accept": "application/vnd.github+json"}).decode("utf-8"))
        asset = next((a for a in rel.get("assets", []) if a.get("name") == name), None)
        m = re.search(r"^%s:\s*([0-9a-f]{64})\s*$" % re.escape(name), rel.get("body") or "", re.M)
        if not asset or not m:
            done_signal.emit("dlfail", "公式の配布ファイルまたは照合値が見つかりませんでした")
            return
        info["size"] = int(asset.get("size") or 0)
        http_get(asset["browser_download_url"], dest=tmp)
        h = hashlib.sha256()
        with open(tmp, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        if h.hexdigest() != m.group(1):
            os.remove(tmp)
            done_signal.emit("badsig", "")
            return
        if name.endswith(".tgz"):
            # 圧縮ファイルの中から本体だけを取り出す（中のファイル名は使わず、決めた場所に書き出す）
            with tarfile.open(tmp, "r:gz") as tf:
                member = next((x for x in tf.getmembers() if x.isfile() and os.path.basename(x.name) == "cloudflared"), None)
                if member is None:
                    done_signal.emit("dlfail", "取得したファイルの中に本体がありませんでした")
                    return
                data = tf.extractfile(member).read()
            with open(tmp, "wb") as f:
                f.write(data)
        os.chmod(tmp, 0o755)
        if IS_MAC:
            subprocess.run(["/usr/bin/xattr", "-d", "com.apple.quarantine", tmp], capture_output=True)
        done_signal.emit("ok", "")
    except Exception as e:  # noqa
        done_signal.emit("dlfail", str(e)[-200:])


def fetch_json(url, headers):
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        if IS_WIN:
            raise
        # Mac の QGIS では Python の証明書が使えないことがあるので、OS 標準の curl で問い合わせ直す
        return json.loads(http_get(url, headers=headers, timeout=5).decode("utf-8"))


def wait_until_published(url, ready_signal, limit=45):
    """新しい URL の住所が世界中に行き渡るのを待つ（行き渡る前に開くと「サーバーが見つかりません」になるため）。
    Cloudflare の公開 DNS に住所（ホスト名）だけを問い合わせる。合言葉は送らない。
    確認できない環境でも、limit 秒たったら先に進む。"""
    host = urllib.parse.urlsplit(url).hostname or ""
    q = "https://cloudflare-dns.com/dns-query?name=%s&type=A" % urllib.parse.quote(host)
    start = time.time()
    while time.time() - start < limit:
        try:
            ans = fetch_json(q, {"Accept": "application/dns-json"})
            if ans.get("Status") == 0 and ans.get("Answer"):
                time.sleep(3)  # 念のため少し余裕をみる
                break
        except Exception:
            pass
        time.sleep(2)
    ready_signal.emit(url)


class Tunnel(QObject):
    # state: "preparing" / "connecting" / "online" / "failed"
    status = pyqtSignal(str, str)
    url_changed = pyqtSignal(str)
    _download_done = pyqtSignal(str, str)
    _published = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.port = None
        self.url = ""
        self.proc = None
        self.downloading = False
        self.wanted = False
        self._download_done.connect(self._downloaded)
        self._published.connect(self._on_published)
        self.pending_url = ""
        self.exe = None
        self.dl_info = {"size": APPROX_SIZE}
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(1000)
        self.progress_timer.timeout.connect(self._progress)
        self.watchdog = QTimer(self)
        self.watchdog.setSingleShot(True)
        self.watchdog.setInterval(60000)
        self.watchdog.timeout.connect(self._slow)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self._launch)

    def _set(self, state, text):
        self.state = state
        self.status.emit(state, text)

    def start(self, port):
        self.port = port
        self.wanted = True
        self.exe = find_tool()
        if self.exe:
            self._launch()
        elif asset_name() is None:
            self._set("failed", "このPCの種類には、接続用の部品の自動準備が対応していません。"
                                "Cloudflare 公式サイトから「cloudflared」を入れると使えるようになります。")
        else:
            self._download()

    def stop(self):
        self.wanted = False
        self.watchdog.stop()
        self.retry.stop()
        self.progress_timer.stop()
        if self.proc is not None:
            p, self.proc = self.proc, None
            try:
                p.finished.disconnect()
            except Exception:
                pass
            p.kill()
            p.waitForFinished(3000)
            p.deleteLater()
        self._set_url("")

    def _set_url(self, url):
        if not url:
            self.pending_url = ""
        if url != self.url:
            self.url = url
            self.url_changed.emit(url)

    # ---------------------------------------------------------- 部品の準備
    def _download(self):
        if self.downloading:
            return
        os.makedirs(tool_dir(), exist_ok=True)
        tmp = tool_path() + ".download"
        if os.path.exists(tmp):
            os.remove(tmp)
        self.downloading = True
        self._set("preparing", "インターネット接続用の部品を準備しています（初回だけ・数十MB）…")
        if IS_WIN:
            self.dl_info = {"size": APPROX_SIZE}
            threading.Thread(target=download_worker, args=(tmp, self._download_done), daemon=True).start()
        else:
            self.dl_info = {"size": 40 * 1024 * 1024}
            threading.Thread(target=download_worker_posix, args=(tmp, self._download_done, self.dl_info),
                             daemon=True).start()
        self.progress_timer.start()

    def _progress(self):
        tmp = tool_path() + ".download"
        if os.path.isfile(tmp):
            got = os.path.getsize(tmp)
            pct = min(99, got * 100 // max(1, self.dl_info.get("size") or APPROX_SIZE))
            self._set("preparing", "インターネット接続用の部品を準備しています（初回だけ）… %d%%" % pct)

    def _downloaded(self, result, detail):
        self.downloading = False
        self.progress_timer.stop()
        tmp = tool_path() + ".download"
        if result == "ok":
            if not self.wanted:
                return
            os.replace(tmp, tool_path())
            self.exe = tool_path()
            self._launch()
            return
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        if result == "badsig":
            self._set("failed", "取得した部品がCloudflare社の正規のものと確認できなかったため、安全のため使いませんでした。")
        else:
            self._set("failed", "インターネット接続用の部品を取得できませんでした。職場のネットワークで外部からの取得が"
                                "制限されている可能性があります。" + ("（詳細: " + detail + "）" if detail else ""))

    # ---------------------------------------------------------- 起動
    def _launch(self):
        if not self.wanted:
            return
        self._set_url("")
        self._set("connecting", "インターネットにつないでいます…（30秒ほどかかることがあります）")
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._ended)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start(self.exe or tool_path(), ["tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:%d" % self.port])
        self.watchdog.start()

    def _read(self):
        if self.proc is None:
            return
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        m = URL_RE.search(text)
        if m and not self.url and not self.pending_url:
            self.watchdog.stop()
            self.pending_url = m.group(0)
            self._set("connecting", "もうすぐ見られるようになります…（URLを世界中に知らせています。数十秒かかることがあります）")
            threading.Thread(target=wait_until_published, args=(self.pending_url, self._published), daemon=True).start()

    def _on_published(self, url):
        if self.wanted and self.proc is not None and url == self.pending_url and not self.url:
            self._set_url(url)
            self._set("online", "どこからでも見られます")

    def _slow(self):
        if not self.url:
            self._set("failed", "1分たってもインターネットにつながりません。職場のネットワークで外部への接続が"
                                "制限されている可能性があります。つながり次第、自動で表示します。")

    def _error(self, err):
        if err == QProcess.ProcessError.FailedToStart:
            self.watchdog.stop()
            self.wanted = False
            self._set("failed", "接続用の部品を起動できませんでした。PCの設定でプログラムの実行が制限されている可能性があります。"
                                "情報システム担当の方にご相談ください。")

    def _ended(self, *args):
        if self.proc is not None:
            self.proc.deleteLater()  # 合図の処理が終わってから片付ける
        self.proc = None
        self.watchdog.stop()
        self._set_url("")
        if self.wanted:
            self._set("failed", "インターネット接続が切れました。15秒後につなぎ直します…")
            self.retry.start(15000)
