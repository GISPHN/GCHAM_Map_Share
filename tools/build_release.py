# -*- coding: utf-8 -*-
"""配布用 ZIP と、QGIS に登録する配布リスト（plugins.xml）を作る。

使い方:  python tools/build_release.py
  - gcham_map_share/metadata.txt の version を読み、dist/gcham_map_share-<version>.zip を作る
    （古い ZIP は消す。__pycache__ や .pyc は入れない）
  - plugins.xml をその版の内容で書き直す
"""
import configparser
import datetime
import os
import zipfile
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = "gcham_map_share"
OWNER_REPO = "GISPHN/GCHAM_Map_Share"
RAW = "https://raw.githubusercontent.com/%s/main/" % OWNER_REPO


def main():
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(os.path.join(ROOT, PKG, "metadata.txt"), encoding="utf-8")
    md = cp["general"]
    ver = md["version"]

    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    for f in os.listdir(dist):
        if f.endswith(".zip"):
            os.remove(os.path.join(dist, f))
    zname = "%s-%s.zip" % (PKG, ver)
    with zipfile.ZipFile(os.path.join(dist, zname), "w", zipfile.ZIP_DEFLATED) as z:
        for r, dirs, files in os.walk(os.path.join(ROOT, PKG)):
            dirs[:] = [d for d in dirs if d != "__pycache__" and not d.startswith(".")]
            for f in sorted(files):
                if f.endswith(".pyc") or f.startswith("."):
                    continue
                full = os.path.join(r, f)
                z.write(full, os.path.relpath(full, ROOT).replace(os.sep, "/"))

    today = datetime.date.today().isoformat() + "T00:00:00"

    def v3(v):
        parts = (v.split(".") + ["0", "0"])[:3]
        return ".".join(parts)

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<plugins>
  <pyqgis_plugin name="{name}" version="{ver}">
    <description><![CDATA[{desc}]]></description>
    <about><![CDATA[{about}]]></about>
    <version>{ver}</version>
    <qgis_minimum_version>{qmin}</qgis_minimum_version>
    <qgis_maximum_version>{qmax}</qgis_maximum_version>
    <homepage><![CDATA[{home}]]></homepage>
    <file_name>{zname}</file_name>
    <icon>{raw}{pkg}/icon.png</icon>
    <author_name><![CDATA[{author}]]></author_name>
    <download_url>{raw}dist/{zname}</download_url>
    <uploaded_by><![CDATA[GISPHN]]></uploaded_by>
    <create_date>2026-12-25T00:00:00</create_date>
    <update_date>{today}</update_date>
    <experimental>{exp}</experimental>
    <deprecated>{dep}</deprecated>
    <tracker><![CDATA[{tracker}]]></tracker>
    <repository><![CDATA[{repo}]]></repository>
    <tags><![CDATA[{tags}]]></tags>
    <downloads>0</downloads>
    <average_vote>0</average_vote>
    <rating_votes>0</rating_votes>
    <external_dependencies></external_dependencies>
    <server>False</server>
  </pyqgis_plugin>
</plugins>
""".format(name=escape(md["name"]), ver=ver, desc=md["description"], about=md["about"],
           qmin=v3(md["qgisMinimumVersion"]), qmax=v3(md.get("qgisMaximumVersion", "4.99")),
           home=md["homepage"], zname=zname, raw=RAW, pkg=PKG, author=md["author"], today=today,
           exp=md.get("experimental", "False"), dep=md.get("deprecated", "False"),
           tracker=md["tracker"], repo=md["repository"], tags=md.get("tags", ""))
    with open(os.path.join(ROOT, "plugins.xml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(xml)
    print("built", zname)


if __name__ == "__main__":
    main()
