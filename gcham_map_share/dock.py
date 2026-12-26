# -*- coding: utf-8 -*-
"""G-CHAM Map Share の操作パネル（QGIS の右側に出るパネル）。"""
import os
import urllib.parse

from qgis.core import QgsProject
from qgis.PyQt.QtCore import Qt, QTimer, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QGuiApplication, QIcon, QPixmap
from qgis.PyQt.QtWidgets import (
    QDockWidget, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from .qr import qr_image
from .server import ShareServer
from .tunnel import Tunnel

HERE = os.path.dirname(os.path.abspath(__file__))
ACCENT = "#007f91"
NAVY = "#173b52"

STYLE = """
QWidget#gcmsRoot { background: #f4f8fb; }
QLabel { color: #1d2733; }
QLabel#title { font-size: 15pt; font-weight: 700; color: %(navy)s; }
QLabel#lead { color: #4a5866; }
QLabel#status { font-size: 11pt; font-weight: 700; padding: 6px 12px; border-radius: 12px; background: #ffffff; }
QFrame#card { background: #ffffff; border: 1px solid #dde3e9; border-radius: 10px; }
QFrame#warn { background: #fff4e6; border: 1px solid #ffc078; border-radius: 10px; }
QPushButton { font-size: 10.5pt; padding: 8px 12px; border-radius: 8px; border: 1px solid #c9d1d9; background: #ffffff; }
QPushButton:hover { border-color: %(accent)s; }
QPushButton#start { font-size: 13pt; font-weight: 700; padding: 12px; color: #ffffff; background: %(accent)s; border: none; }
QPushButton#start[running="true"] { background: #c92a2a; }
QLineEdit { font-family: Consolas, Menlo, monospace; padding: 6px; border: 1px solid #c9d1d9; border-radius: 6px; background: #f7f9fa; }
QToolButton#help { border: none; color: %(accent)s; font-weight: 700; text-align: left; }
""" % {"accent": ACCENT, "navy": NAVY}

HELP_TEXT = """<b>つながらないとき</b><br>
・「部品を取得できない」「1分たってもつながらない」と出る場合、職場のネットワークで外部への接続が制限されている可能性があります。
情報システム担当の方にご相談ください。<br>
・個人情報を含む地図を共有する場合は、所属のルール（外部サービスの利用や個人情報の取り扱い）に沿っているか事前に確認してください。<br>
・タブレットで「サーバーが見つかりません」と出たら、少し待ってからページを再読み込みしてください（共有を始めた直後に起こることがあります）。<br>
・「このPCで開いてみる」は、インターネットにつながっていなくても使えます（見え方の確認用）。<br>
・共有中はPCの電源を切ったりスリープにしたりしないでください。QGISを閉じると共有も終わります。"""


def greeting(kind, hour=None):
    """共有の開始(start)・終了(end)のあいさつ。時間帯で文面を変える。"""
    if hour is None:
        import datetime
        hour = datetime.datetime.now().hour
    # 早朝 5〜8時（早出をねぎらう）/ 朝 8〜11時 / 昼 11〜16時(15時台まで) / 夕方 16〜18時 /
    # 夜間 18〜翌5時（残業をねぎらう）
    if 5 <= hour < 8:
        slot = "early"
    elif 8 <= hour < 11:
        slot = "morning"
    elif 11 <= hour < 16:
        slot = "day"
    elif 16 <= hour < 18:
        slot = "evening"
    else:
        slot = "night"
    words = {
        "start": {
            "early": "朝早くからお疲れさまです。",
            "morning": "おはようございます。本日もよろしくお願いします。",
            "day": "本日もお仕事お疲れ様です。",
            "evening": "本日も一日お疲れ様です。",
            "night": "遅くまでお疲れさまです。",
        },
        "end": {
            "early": "朝早くからお疲れさまでした。休憩もとってくださいね。",
            "morning": "お疲れ様でした。",
            "day": "お疲れ様でした。",
            "evening": "本日もお疲れ様でした。ゆっくり休んでくださいね。",
            "night": "遅くまでお疲れさまでした。無理をせず休んでくださいね。",
        },
    }
    return words[kind][slot]


class ShareDock(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("G-CHAM 地図共有", parent)
        self.iface = iface
        self.setObjectName("GChamMapShareDock")
        self.server = ShareServer(self)
        self.server.view_provider = self._canvas_view
        self.tunnel = Tunnel(self)
        self.tunnel_state = ("idle", "")
        self._build()
        self.server.changed.connect(self.refresh)
        self.server.message.connect(self._notify)
        self.tunnel.status.connect(self._tunnel_status)
        self.tunnel.url_changed.connect(lambda u: self.refresh())
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def _canvas_view(self):
        try:
            c = self.iface.mapCanvas()
            return c.extent(), c.mapSettings().destinationCrs()
        except Exception:
            return None, None

    # ------------------------------------------------------------ 画面
    def _build(self):
        root = QWidget()
        root.setObjectName("gcmsRoot")
        root.setStyleSheet(STYLE)
        v = QVBoxLayout(root)
        v.setContentsMargins(14, 14, 14, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        ico = QLabel()
        ico.setPixmap(QIcon(os.path.join(HERE, "icon.svg")).pixmap(40, 40))
        head.addWidget(ico)
        t = QLabel("G-CHAM 地図共有")
        t.setObjectName("title")
        head.addWidget(t, 1)
        v.addLayout(head)

        self.lead = QLabel("今QGISで開いているプロジェクトを、タブレットのブラウザで見られるようにします。"
                           "タブレットごとに、レイヤの表示・非表示を自由に切り替えられます。")
        self.lead.setObjectName("lead")
        self.lead.setWordWrap(True)
        v.addWidget(self.lead)

        self.start_btn = QPushButton("共有を開始する")
        self.start_btn.setObjectName("start")
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.clicked.connect(self.toggle)
        v.addWidget(self.start_btn)

        self.status = QLabel()
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        self.project = QLabel()
        self.project.setWordWrap(True)
        v.addWidget(self.project)

        # 二次元コードとURL
        self.share_box = QFrame()
        self.share_box.setObjectName("card")
        sv = QVBoxLayout(self.share_box)
        sv.setContentsMargins(12, 12, 12, 12)
        cap1 = QLabel("<b>① タブレットのカメラで読み取る</b>")
        sv.addWidget(cap1)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setMinimumHeight(240)
        self.qr.setWordWrap(True)
        sv.addWidget(self.qr)
        self.qr_big = QPushButton("二次元コードを大きく表示する")
        self.qr_big.clicked.connect(self.open_qr_page)
        sv.addWidget(self.qr_big)
        sv.addSpacing(6)
        sv.addWidget(QLabel("<b>② または、URLを送る</b>"))
        self.url = QLineEdit()
        self.url.setReadOnly(True)
        self.url.setMinimumWidth(80)
        self.url.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        sv.addWidget(self.url)
        row = QHBoxLayout()
        self.copy_btn = QPushButton("URLをコピー")
        self.copy_btn.clicked.connect(self.copy_url)
        row.addWidget(self.copy_btn)
        self.local_btn = QPushButton("このPCで開いてみる")
        self.local_btn.clicked.connect(self.open_local)
        row.addWidget(self.local_btn)
        sv.addLayout(row)
        self.clients = QLabel()
        sv.addWidget(self.clients)
        v.addWidget(self.share_box)

        self.warn = QFrame()
        self.warn.setObjectName("warn")
        wv = QVBoxLayout(self.warn)
        wv.setContentsMargins(12, 10, 12, 10)
        w = QLabel("<b>URLを知っている人は誰でも地図を見られます。</b><br>送るのは見てほしい人だけにしてください。"
                   "見られたくなくなったら、下のボタンでURLを作り直すと、これまでのURLはすぐ使えなくなります。")
        w.setWordWrap(True)
        wv.addWidget(w)
        self.rotate_btn = QPushButton("URLを作り直す（今のURLを使えなくする）")
        self.rotate_btn.clicked.connect(self.rotate)
        wv.addWidget(self.rotate_btn)
        v.addWidget(self.warn)

        self.help_btn = QToolButton()
        self.help_btn.setObjectName("help")
        self.help_btn.setText("▶ つながらないとき・注意すること")
        self.help_btn.setCheckable(True)
        self.help_btn.toggled.connect(self._toggle_help)
        v.addWidget(self.help_btn)
        self.help = QLabel(HELP_TEXT)
        self.help.setWordWrap(True)
        self.help.setTextFormat(Qt.TextFormat.RichText)
        self.help.hide()
        v.addWidget(self.help)
        v.addStretch(1)

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(root)
        area.setMinimumWidth(320)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(area)

    def _toggle_help(self, on):
        self.help.setVisible(on)
        self.help_btn.setText(("▼ " if on else "▶ ") + "つながらないとき・注意すること")

    # ------------------------------------------------------------ 操作
    def toggle(self):
        if self.server.active:
            if QMessageBox.question(self, "G-CHAM 地図共有", "共有を終了しますか？\nタブレットからは見られなくなります。") \
                    != QMessageBox.StandardButton.Yes:
                return
            self.stop()
            self._greet(greeting("end") + "地図の共有を終了しました。")
        else:
            if not QgsProject.instance().mapLayers():
                QMessageBox.information(self, "G-CHAM 地図共有", "先にQGISでプロジェクトを開いてください。")
                return
            self.server.start()
            self.tunnel.start(self.server.port)
            self.timer.start()
            self._greet(greeting("start") + "地図の共有を始めました。二次元コードができるまで少しお待ちください。")
        self.refresh()

    def stop(self):
        self.tunnel.stop()
        self.server.stop()
        self.timer.stop()
        self.tunnel_state = ("idle", "")
        self.refresh()

    def public_url(self):
        if self.server.active and self.tunnel.url and self.server.token:
            return self.tunnel.url + "/m/" + self.server.token + "/"
        return ""

    def local_url(self):
        if self.server.active and self.server.token:
            return "http://127.0.0.1:%d/m/%s/" % (self.server.port, self.server.token)
        return ""

    def copy_url(self):
        u = self.public_url()
        if u:
            QGuiApplication.clipboard().setText(u)
            self._notify("URLをコピーしました。メールやチャットに貼り付けて送れます。")

    def open_local(self):
        if self.local_url():
            QDesktopServices.openUrl(QUrl(self.local_url()))

    def open_qr_page(self):
        u = self.public_url()
        if u:
            QDesktopServices.openUrl(QUrl("http://127.0.0.1:%d/__local/qr#%s" % (self.server.port, urllib.parse.quote(u, safe=""))))

    def rotate(self):
        if QMessageBox.question(self, "G-CHAM 地図共有", "URLを作り直しますか？\n今のURL（二次元コード）で見ている人は、見られなくなります。") \
                != QMessageBox.StandardButton.Yes:
            return
        self.server.new_token()
        self._notify("新しいURLにしました。見てほしい人に送り直してください。")

    def _notify(self, text):
        try:
            self.iface.messageBar().pushInfo("G-CHAM 地図共有", text)
        except Exception:
            pass

    def _greet(self, text):
        """共有の開始・終了のあいさつ。数秒で自然に消える。"""
        try:
            from qgis.core import Qgis
            self.iface.messageBar().pushMessage("G-CHAM 地図共有", text, Qgis.MessageLevel.Success, 8)
        except Exception:
            pass

    def _tunnel_status(self, state, text):
        self.tunnel_state = (state, text)
        self.refresh()

    # ------------------------------------------------------------ 表示の更新
    def refresh(self):
        running = self.server.active
        self.start_btn.setText("共有を終了する" if running else "共有を開始する")
        self.start_btn.setProperty("running", "true" if running else "false")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        self.lead.setVisible(not running)
        for w in (self.share_box, self.warn, self.project):
            w.setVisible(running)
        state, text = self.tunnel_state
        url = self.public_url()
        if not running:
            self._status("#8a96a3", "共有していません")
        elif url:
            self._status("#2b8a3e", "共有中：URLを知っている人だけが見られます")
        elif state == "failed":
            self._status("#c92a2a", text)
        else:
            self._status("#c9a400", text or "準備しています…")
        if running and self.server.meta:
            n = len(self.server.layers)
            self.project.setText("共有中のプロジェクト：<b>%s</b>（%d レイヤ）<br>"
                                 "<span style='color:#5b6876'>QGISで色やレイヤを変えると、数秒でタブレットにも反映されます。</span>"
                                 % (self.server.meta["title"], n))
        self.url.setText(url or ("（インターネット用のURLはまだありません）" if running else ""))
        self.url.setCursorPosition(0)
        self.copy_btn.setEnabled(bool(url))
        self.qr_big.setEnabled(bool(url))
        if url:
            key = url
            if getattr(self, "_qr_for", None) != key:
                img = qr_image(url, 240)
                if img is not None:
                    self.qr.setPixmap(QPixmap.fromImage(img))
                else:
                    self.qr.setText("この環境ではここに二次元コードを表示できません。\n下の「二次元コードを大きく表示する」を押してください。")
                self._qr_for = key
        else:
            self._qr_for = None
            self.qr.setPixmap(QPixmap())
            self.qr.setText(text if running and text else "準備しています…")
        if running:
            self.clients.setText("見ている端末：%d 台（直近2分）" % self.server.active_clients())

    def _status(self, color, text):
        self.status.setText("<span style='color:%s'>●</span> %s" % (color, text))

    def closeEvent(self, e):
        # パネルを閉じても共有は続ける（もう一度アイコンを押すと戻る）
        super().closeEvent(e)
