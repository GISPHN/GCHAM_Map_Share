# -*- coding: utf-8 -*-
"""G-CHAM Map Share: QGIS で開いているプロジェクトをタブレットへ配信する小さな Web サーバー。

- 通信の受付は別スレッド、地図の描画は QGIS のメインスレッドで非同期に行う
  （QgsMapRendererParallelJob を使うので QGIS の画面は固まらない）。
- タブレットごとにレイヤの表示/非表示を選べるよう、レイヤ単位のタイルを配信する。
- URL には推測できない合言葉(token)が入り、合言葉が違えば何も見せない。
"""
import base64
import hashlib
import json
import os
import queue
import secrets
import threading
import time
import traceback
import urllib.parse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest,
    QgsGeometry, QgsLayerTreeGroup, QgsLayerTreeLayer, QgsMapLayer,
    QgsMapRendererParallelJob, QgsMapSettings, QgsPointXY, QgsProject, QgsRectangle,
    QgsSymbolLayerUtils, QgsVectorLayer,
)
from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QObject, QSize, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QImage

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
TILE_PX = 512   # 高精細タブレット向けに 256px タイルを 2 倍の解像度で描く
META_BUF = 128  # ラベルがタイル境界で切れにくいよう周囲を余分に描く
ORIGIN = 20037508.342789244
MAX_CACHE = 6000
MAX_PARALLEL = 3
POINT_SCALES = {"1": 1.0, "1.6": 1.6, "2.2": 2.2}   # タブレットで選べる「点の大きさ」
# 見た目や中身が変わったときだけ出る合図（背景地図の読み込みなどでは出ないもの）
WATCH_SIGNALS = ("rendererChanged", "styleChanged", "opacityChanged", "editingStopped", "afterCommitChanges")


def png_bytes(img):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def tile_bounds(z, x, y):
    size = 2 * ORIGIN / (2 ** z)
    minx = -ORIGIN + x * size
    maxy = ORIGIN - y * size
    return minx, maxy - size, minx + size, maxy


def xyz_source(layer):
    """XYZ タイル (地理院・OSM など) ならその URL。タブレットが直接読み込む。"""
    if layer.type() != QgsMapLayer.LayerType.RasterLayer or layer.providerType() != "wms":
        return None
    src = layer.source()
    if "type=xyz" not in src:
        return None
    params = urllib.parse.parse_qs(src, keep_blank_values=True)
    url = urllib.parse.unquote(params.get("url", [""])[0])
    if not url.startswith("https://"):
        return None
    try:
        zmin = int(params.get("zmin", ["0"])[0] or 0)
        zmax = int(params.get("zmax", ["18"])[0] or 18)
    except ValueError:
        zmin, zmax = 0, 18
    return {"url": url, "minzoom": zmin, "maxzoom": zmax}


def legend_items(layer):
    out = []
    if not isinstance(layer, QgsVectorLayer) or layer.renderer() is None:
        return out
    try:
        items = layer.renderer().legendSymbolItems()
    except Exception:
        return out
    for it in items[:40]:
        sym = it.symbol()
        if sym is None:
            continue
        try:
            img = QgsSymbolLayerUtils.symbolPreviewPixmap(sym, QSize(40, 40)).toImage()
            out.append({"label": it.label() or "",
                        "icon": "data:image/png;base64," + base64.b64encode(png_bytes(img)).decode()})
        except Exception:
            continue
    return out


class ShareServer(QObject):
    """QGIS のメインスレッドで生成して使う。"""

    changed = pyqtSignal()          # 状態が変わった（パネルの表示を更新する合図）
    message = pyqtSignal(str)       # 利用者に知らせたいこと

    def __init__(self, parent=None):
        super().__init__(parent)
        self.token = None
        self.version = 0
        self.meta = None
        self.layers = {}            # lid -> (QGIS のレイヤ id, 範囲 EPSG:3857)
        self.cache = OrderedDict()
        self.cache_lock = threading.Lock()
        self.clients = {}
        self.httpd = None
        self.port = None
        self.jobs = queue.Queue()
        self.running_jobs = []
        self.pending_tiles = []
        self.empty_png = None
        self.project_key = None
        self.merc = QgsCoordinateReferenceSystem("EPSG:3857")
        self.wgs = QgsCoordinateReferenceSystem("EPSG:4326")

        self.pump = QTimer(self)
        self.pump.setInterval(15)
        self.pump.timeout.connect(self._pump)
        self.rebuild_timer = QTimer(self)
        self.rebuild_timer.setSingleShot(True)
        self.rebuild_timer.setInterval(1500)
        self.rebuild_timer.timeout.connect(self.rebuild)
        self._watched = []
        self.view_provider = None   # QGIS で今見ている範囲を返す関数（パネルが設定する）

    # ------------------------------------------------------------ 開始・終了
    @property
    def active(self):
        return self.httpd is not None

    def start(self):
        if self.active:
            return
        img = QImage(1, 1, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        self.empty_png = png_bytes(img)
        self.new_token()
        self.rebuild()
        handler = make_handler(self)
        self.httpd = QuietServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.pump.start()
        prj = QgsProject.instance()
        for sig in (prj.layersAdded, prj.layersRemoved, prj.layerTreeRoot().addedChildren,
                    prj.layerTreeRoot().removedChildren, prj.layerTreeRoot().nameChanged,
                    prj.layerTreeRoot().layerOrderChanged):
            self._connect(sig, self.schedule_rebuild)
        self._connect(prj.readProject, self.on_project_opened)
        self._connect(prj.cleared, self.on_project_opened)
        self.changed.emit()

    def stop(self):
        if not self.active:
            return
        for sig, slot in self._watched:
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        self._watched = []
        self._disconnect_layers()
        self.pump.stop()
        httpd, self.httpd = self.httpd, None
        threading.Thread(target=httpd.shutdown, daemon=True).start()
        self.meta = None
        self.token = None
        with self.cache_lock:
            self.cache.clear()
        self.changed.emit()

    def _connect(self, sig, slot):
        sig.connect(slot)
        self._watched.append((sig, slot))

    def new_token(self):
        self.token = secrets.token_urlsafe(18)
        self.clients.clear()
        self.changed.emit()

    def active_clients(self):
        now = time.time()
        return sum(1 for t in self.clients.values() if now - t < 120)

    # ------------------------------------------------------------ プロジェクトの変化
    def schedule_rebuild(self, *args):
        if self.active:
            self.rebuild_timer.start()

    def on_project_opened(self, *args):
        if not self.active:
            return
        # 別のプロジェクトになったら URL も新しくする（前の地図を見ていた人に新しい地図が見えないように）
        self.new_token()
        self.rebuild()
        self.message.emit("QGISで別のプロジェクトが開かれたので、URLを新しくしました。タブレットには二次元コードかURLを渡し直してください。")

    def _disconnect_layers(self):
        for lyr, slot in getattr(self, "_layer_slots", []):
            for sig in WATCH_SIGNALS:
                try:
                    getattr(lyr, sig).disconnect(slot)
                except Exception:
                    pass
        self._layer_slots = []

    def rebuild(self):
        prj = QgsProject.instance()
        self._disconnect_layers()
        layers = {}
        order = []
        to_merc = lambda lyr: QgsCoordinateTransform(lyr.crs(), self.merc, prj)  # noqa: E731

        def extent_of(lyr):
            try:
                e = lyr.extent()
                if e.isNull() or e.isEmpty():
                    return None
                r = to_merc(lyr).transformBoundingBox(e)
                return [r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum()]
            except Exception:
                return None

        def walk(node):
            items = []
            for c in node.children():
                if isinstance(c, QgsLayerTreeLayer):
                    lyr = c.layer()
                    if lyr is None or not lyr.isValid():
                        continue
                    lid = hashlib.sha1(lyr.id().encode()).hexdigest()[:12]
                    layers[lid] = (lyr.id(), extent_of(lyr))
                    order.append(lid)
                    is_vec = isinstance(lyr, QgsVectorLayer)
                    geom = "raster"
                    if is_vec:
                        geom = {Qgis.GeometryType.Point: "point", Qgis.GeometryType.Line: "line",
                                Qgis.GeometryType.Polygon: "polygon"}.get(lyr.geometryType(), "other")
                    items.append({
                        "kind": "layer", "id": lid, "name": c.name(),
                        "visible": bool(c.itemVisibilityChecked()),
                        "geom": geom, "xyz": xyz_source(lyr), "identify": is_vec,
                        "legend": legend_items(lyr),
                        "opacity": round(lyr.opacity(), 2),
                        "count": int(lyr.featureCount()) if is_vec else None,
                    })
                    slot = self.schedule_rebuild
                    for sig in WATCH_SIGNALS:
                        try:
                            getattr(lyr, sig).connect(slot)
                        except Exception:
                            pass
                    self._layer_slots.append((lyr, slot))
                elif isinstance(c, QgsLayerTreeGroup):
                    items.append({"kind": "group", "name": c.name(),
                                  "visible": bool(c.itemVisibilityChecked()),
                                  "expanded": bool(c.isExpanded()), "children": walk(c)})
            return items

        tree = walk(prj.layerTreeRoot())
        view = None
        tr = QgsCoordinateTransform(self.merc, self.wgs, prj)
        # 最初に見せる範囲：QGIS で今見ている範囲 → 表示中レイヤ全体の範囲
        if self.view_provider is not None:
            try:
                rect, crs = self.view_provider()
                if rect is not None and not rect.isEmpty():
                    e = QgsCoordinateTransform(crs, self.wgs, prj).transformBoundingBox(rect)
                    view = [e.xMinimum(), e.yMinimum(), e.xMaximum(), e.yMaximum()]
            except Exception:
                view = None
        boxes = []
        for lid, (qid, ext) in layers.items():
            node = prj.layerTreeRoot().findLayer(qid)
            lyr = prj.mapLayer(qid)
            if ext and node is not None and node.isVisible() and not xyz_source(lyr):
                boxes.append(ext)
        if not boxes:
            boxes = [ext for (_, ext) in layers.values() if ext]
        if boxes and view is None:
            r = QgsRectangle(min(b[0] for b in boxes), min(b[1] for b in boxes),
                             max(b[2] for b in boxes), max(b[3] for b in boxes))
            e = tr.transformBoundingBox(r)
            view = [e.xMinimum(), e.yMinimum(), e.xMaximum(), e.yMaximum()]
        title = prj.title() or (prj.baseName() if prj.fileName() else "QGISの地図")
        self.version += 1
        meta = {"title": title, "tree": tree, "order": order, "view": view, "version": self.version}
        with self.cache_lock:
            self.cache.clear()
            self.layers = layers
            self.meta = meta
        self.changed.emit()

    # ------------------------------------------------------------ メインスレッドでの処理
    def call_main(self, fn, *args, timeout=60):
        """通信スレッドから呼ぶ。fn はメインスレッドで実行され、結果を返す。"""
        done = threading.Event()
        box = {}

        def job():
            try:
                box["v"] = fn(*args)
            except Exception as e:  # noqa
                box["e"] = e
                traceback.print_exc()
            done.set()

        self.jobs.put(job)
        if not done.wait(timeout):
            raise TimeoutError
        if "e" in box:
            raise box["e"]
        return box["v"]

    def request_tile(self, lid, z, x, y, scale=1.0, timeout=90):
        """通信スレッドから呼ぶ。描画が終わるまで待って PNG を返す。"""
        key = (self.version, lid, z, x, y, scale)
        with self.cache_lock:
            data = self.cache.get(key)
            if data is not None:
                self.cache.move_to_end(key)
                return data
        done = threading.Event()
        box = {}
        self.jobs.put(lambda: self.pending_tiles.append((key, done, box)))
        if not done.wait(timeout):
            raise TimeoutError
        if "e" in box:
            raise box["e"]
        with self.cache_lock:
            self.cache[key] = box["v"]
            while len(self.cache) > MAX_CACHE:
                self.cache.popitem(last=False)
        return box["v"]

    def _pump(self):
        try:
            while True:
                self.jobs.get_nowait()()
        except queue.Empty:
            pass
        while self.pending_tiles and len(self.running_jobs) < MAX_PARALLEL:
            key, done, box = self.pending_tiles.pop(0)
            try:
                self._start_tile(key, done, box)
            except Exception as e:  # noqa
                box["e"] = e
                done.set()

    def _start_tile(self, key, done, box):
        ver, lid, z, x, y, scale = key
        entry = self.layers.get(lid)
        lyr = QgsProject.instance().mapLayer(entry[0]) if entry else None
        if lyr is None:
            box["v"] = self.empty_png
            done.set()
            return
        ext = entry[1]
        minx, miny, maxx, maxy = tile_bounds(z, x, y)
        if ext is not None and (ext[2] < minx or ext[0] > maxx or ext[3] < miny or ext[1] > maxy):
            box["v"] = self.empty_png
            done.set()
            return
        res = (maxx - minx) / TILE_PX
        buf = META_BUF * res
        full = TILE_PX + 2 * META_BUF
        ms = QgsMapSettings()
        ms.setLayers([lyr])
        ms.setDestinationCrs(self.merc)
        ms.setTransformContext(QgsProject.instance().transformContext())
        ms.setOutputSize(QSize(full, full))
        # 点のレイヤは、タブレットの指で押しやすいよう記号を拡大して描く（線・面はそのまま）
        is_point = isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == Qgis.GeometryType.Point
        ms.setOutputDpi(192 * (scale if is_point else 1.0))
        ms.setExtent(QgsRectangle(minx - buf, miny - buf, maxx + buf, maxy + buf))
        ms.setBackgroundColor(QColor(0, 0, 0, 0))
        ms.setOutputImageFormat(QImage.Format.Format_ARGB32_Premultiplied)
        ms.setFlag(Qgis.MapSettingsFlag.Antialiasing, True)
        ms.setFlag(Qgis.MapSettingsFlag.DrawLabeling, True)
        ms.setFlag(Qgis.MapSettingsFlag.UseAdvancedEffects, True)
        job = QgsMapRendererParallelJob(ms)

        def finished():
            try:
                img = job.renderedImage().copy(META_BUF, META_BUF, TILE_PX, TILE_PX)
                box["v"] = png_bytes(img)
            except Exception as e:  # noqa
                box["e"] = e
            done.set()
            # 合図の処理中に部品を片付けると QGIS が落ちるので、処理が終わってから片付ける
            QTimer.singleShot(0, lambda: job in self.running_jobs and self.running_jobs.remove(job))

        job.finished.connect(finished)
        self.running_jobs.append(job)
        job.start()

    def identify(self, lids, lng, lat, z, scale=1.0):
        """タップした場所の地物を探す。指で押しやすいよう、点・線は周りを広めに探し、近い順に返す。"""
        prj = QgsProject.instance()
        to_merc = QgsCoordinateTransform(self.wgs, self.merc, prj)
        to_wgs = QgsCoordinateTransform(self.merc, self.wgs, prj)
        pt = to_merc.transform(QgsPointXY(lng, lat))
        px = 2 * ORIGIN / (256 * 2 ** z)            # 画面 1 ピクセルの長さ (m)
        tol_point = (22 + 8 * scale) * px            # 点：指先の大きさ＋記号の大きさ
        tol_line = 18 * px
        click_merc = QgsGeometry.fromPointXY(pt)
        names = {}

        def collect(items):
            for it in items:
                if it["kind"] == "layer":
                    names[it["id"]] = it["name"]
                else:
                    collect(it["children"])

        collect(self.meta["tree"])
        results = []
        for lid in [l for l in self.meta["order"] if l in lids]:
            entry = self.layers.get(lid)
            lyr = prj.mapLayer(entry[0]) if entry else None
            if not isinstance(lyr, QgsVectorLayer):
                continue
            gtype = lyr.geometryType()
            tol = tol_point if gtype == Qgis.GeometryType.Point else tol_line
            if gtype == Qgis.GeometryType.Polygon:
                tol = px
            to_layer = QgsCoordinateTransform(self.merc, lyr.crs(), prj)
            from_layer = QgsCoordinateTransform(lyr.crs(), self.merc, prj)
            rect = to_layer.transformBoundingBox(QgsRectangle(pt.x() - tol, pt.y() - tol, pt.x() + tol, pt.y() + tol))
            click_layer = QgsGeometry.fromPointXY(to_layer.transform(pt))
            hits = []
            for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect).setLimit(200)):
                g = f.geometry()
                if g is None or g.isEmpty():
                    continue
                if gtype == Qgis.GeometryType.Polygon:
                    if not g.contains(click_layer):
                        continue
                    dist, at = 0.0, None
                else:
                    gm = QgsGeometry(g)
                    gm.transform(from_layer)
                    dist = gm.distance(click_merc)
                    if dist > tol:
                        continue
                    near = gm.nearestPoint(click_merc).asPoint()
                    w = to_wgs.transform(near)
                    at = [w.x(), w.y()]
                attrs = []
                for fld, val in zip(lyr.fields(), f.attributes()):
                    empty = val is None or (hasattr(val, "isNull") and val.isNull())
                    attrs.append([fld.displayName(), "" if empty else str(val)])
                hits.append((dist, {"attrs": attrs, "at": at}))
            if hits:
                hits.sort(key=lambda h: h[0])
                results.append({"layer": names.get(lid, lyr.name()), "geom": "point" if gtype == Qgis.GeometryType.Point
                                else ("line" if gtype == Qgis.GeometryType.Line else "polygon"),
                                "dist": hits[0][0], "total": len(hits),
                                "features": [h[1] for h in hits[:5]]})
        # 点・線は近いものを先に、面は後に（面は広く、点の下にあることが多いため）
        results.sort(key=lambda r: (r["geom"] == "polygon", r["dist"]))
        return results[:5]


# ---------------------------------------------------------------- HTTP
MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
        ".json": "application/json; charset=utf-8"}

NOT_FOUND_HTML = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>地図共有</title><body style="font-family:sans-serif;padding:2em;line-height:1.8;font-size:18px">
<h1 style="font-size:22px">このURLは使えません</h1>
<p>URLが古くなったか、共有が終了しています。<br>地図を共有している人に、新しいURLか二次元コードをもらってください。</p></body>"""

QR_PAGE = """<!doctype html><meta charset="utf-8"><title>二次元コード</title>
<body style="font-family:sans-serif;text-align:center;padding:30px">
<h1 style="font-size:22px">タブレットのカメラで読み取ってください</h1><div id="q"></div>
<p id="u" style="word-break:break-all;color:#555"></p>
<script src="/__local/qrcode.js"></script><script>
var u=decodeURIComponent(location.hash.slice(1));var q=qrcode(0,"M");q.addData(u);q.make();
document.getElementById("q").innerHTML=q.createImgTag(10,20);document.getElementById("u").textContent=u;</script>"""


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def make_handler(srv):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "G-CHAM-Map-Share"

        def log_message(self, fmt, *args):
            pass

        def send(self, code, body, ctype="text/plain; charset=utf-8", cache="no-store", extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_json(self, obj, code=200):
            self.send(code, json.dumps(obj, ensure_ascii=False), MIME[".json"])

        def send_file(self, name):
            path = os.path.normpath(os.path.join(WEB, name))
            if not path.startswith(WEB + os.sep) or not os.path.isfile(path):
                return self.send(404, "not found")
            with open(path, "rb") as f:
                data = f.read()
            cache = "public, max-age=86400" if os.sep + "vendor" + os.sep in path else "no-cache"
            self.send(200, data, MIME.get(os.path.splitext(path)[1], "application/octet-stream"), cache)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            try:
                self.route()
            except (ConnectionError, TimeoutError):
                pass
            except Exception:
                traceback.print_exc()
                try:
                    self.send(500, "error")
                except Exception:
                    pass

        def is_local(self):
            return self.client_address[0] in ("127.0.0.1", "::1") and not self.headers.get("Cf-Connecting-Ip")

        def route(self):
            u = urllib.parse.urlsplit(self.path)
            parts = [p for p in u.path.split("/") if p]
            # PC だけが開ける二次元コード表示ページ（QGIS 内で描けない環境向け）
            if parts[:1] == ["__local"] and self.is_local():
                if parts[1:] == ["qr"]:
                    return self.send(200, QR_PAGE, MIME[".html"])
                if parts[1:] == ["qrcode.js"]:
                    return self.send_file("vendor/qrcode.js")
            if len(parts) < 2 or parts[0] != "m" or not srv.token or not secrets.compare_digest(parts[1], srv.token):
                return self.send(404, NOT_FOUND_HTML, MIME[".html"])
            who = (self.headers.get("Cf-Connecting-Ip") or self.client_address[0]) + "|" + (self.headers.get("User-Agent") or "")[:60]
            srv.clients[who] = time.time()
            rest = parts[2:]
            if not rest:
                if not u.path.endswith("/"):
                    return self.send(301, "", extra={"Location": u.path + "/"})
                return self.send_file("index.html")
            if rest[0] == "api":
                return self.api(rest[1:], urllib.parse.parse_qs(u.query))
            if rest[0] in ("app.js", "app.css", "icon.svg") or rest[0] == "vendor":
                return self.send_file("/".join(rest))
            return self.send(404, "not found")

        def api(self, rest, q):
            meta = srv.meta
            if not rest:
                return self.send(404, "")
            if rest[0] == "meta":
                if meta is None:
                    return self.send_json({"error": "PC側で地図を準備中です"}, 503)
                return self.send_json(meta)
            if rest[0] == "version":
                return self.send_json({"version": srv.version})
            if rest[0] == "tile" and len(rest) == 6:
                lid, z, x, y = rest[2], rest[3], rest[4], rest[5].split(".")[0]
                if lid not in srv.layers or not (z.isdigit() and x.isdigit() and y.isdigit()):
                    return self.send(404, "")
                z, x, y = int(z), int(x), int(y)
                if z > 22 or x >= 2 ** z or y >= 2 ** z:
                    return self.send(404, "")
                scale = POINT_SCALES.get(q.get("s", ["1"])[0], 1.0)
                return self.send(200, srv.request_tile(lid, z, x, y, scale), "image/png", "private, max-age=3600")
            if rest[0] == "identify" and meta is not None:
                try:
                    lids = [l for l in q.get("layers", [""])[0].split(",") if l in srv.layers]
                    lng, lat, z = float(q["lng"][0]), float(q["lat"][0]), float(q["z"][0])
                    scale = POINT_SCALES.get(q.get("s", ["1"])[0], 1.0)
                except Exception:
                    return self.send(400, "")
                return self.send_json(srv.call_main(srv.identify, lids, lng, lat, z, scale))
            return self.send(404, "")

    return Handler
