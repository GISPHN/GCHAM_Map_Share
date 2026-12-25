# -*- coding: utf-8 -*-


def classFactory(iface):  # noqa: N802 (QGIS の決まった名前)
    from .plugin import GChamMapSharePlugin
    return GChamMapSharePlugin(iface)
