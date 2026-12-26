# -*- coding: utf-8 -*-
"""二次元コードを QGIS の画面内で作る。

二次元コードの計算には同梱の qrcode-generator (MIT License, Kazuhiko Arase) を、Qt に組み込まれた
JavaScript エンジンで動かす。外部のコード作成サイトに URL を送らないので、合言葉が外に出ない。
JavaScript エンジンが使えない環境では None を返し、呼び出し側がブラウザ表示に切り替える。
"""
import os

from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QImage, QPainter

try:
    from PyQt6.QtQml import QJSEngine
except Exception:  # QGIS 3 (Qt5)
    try:
        from PyQt5.QtQml import QJSEngine
    except Exception:
        QJSEngine = None

_engine = None
_fn = None

JS_FN = """(function (t) {
  var q = qrcode(0, 'M'); q.addData(t); q.make();
  var n = q.getModuleCount(), s = '';
  for (var y = 0; y < n; y++) { for (var x = 0; x < n; x++) s += q.isDark(y, x) ? '1' : '0'; }
  return n + ':' + s;
})"""


def _load():
    global _engine, _fn
    if _fn is not None or QJSEngine is None:
        return _fn
    path = os.path.join(os.path.dirname(__file__), "web", "vendor", "qrcode.js")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    eng = QJSEngine()
    r = eng.evaluate(src)
    if r.isError():
        return None
    fn = eng.evaluate(JS_FN)
    if fn.isError():
        return None
    _engine, _fn = eng, fn
    return _fn


def qr_image(text, size=260):
    try:
        fn = _load()
        if fn is None:
            return None
        res = fn.call([text]).toString()
        n_str, bits = res.split(":", 1)
        n = int(n_str)
    except Exception:
        return None
    quiet = 4
    total = n + quiet * 2
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("black"))
    cell = size / total
    for y in range(n):
        row = bits[y * n:(y + 1) * n]
        for x, b in enumerate(row):
            if b == "1":
                p.drawRect(QRectF((x + quiet) * cell, (y + quiet) * cell, cell + 0.6, cell + 0.6))
    p.end()
    return img
