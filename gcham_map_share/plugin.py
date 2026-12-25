# -*- coding: utf-8 -*-
import os

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon

try:
    from qgis.PyQt.QtGui import QAction  # QGIS 4 (Qt6)
except ImportError:
    from qgis.PyQt.QtWidgets import QAction  # QGIS 3 (Qt5)

HERE = os.path.dirname(os.path.abspath(__file__))
MENU = "G-CHAM Map Share"


class GChamMapSharePlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dock = None

    def initGui(self):
        self.action = QAction(QIcon(os.path.join(HERE, "icon.svg")), "G-CHAM 地図共有（タブレットで見る）",
                              self.iface.mainWindow())
        self.action.setToolTip("G-CHAM Map Share：今のプロジェクトをタブレットと共有します")
        self.action.triggered.connect(self.show)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu(MENU, self.action)
        QgsApplication.instance().aboutToQuit.connect(self._quit)

    def show(self):
        if self.dock is None:
            from .dock import ShareDock
            self.dock = ShareDock(self.iface, self.iface.mainWindow())
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.show()
        self.dock.raise_()

    def _quit(self):
        if self.dock is not None:
            self.dock.stop()

    def unload(self):
        try:
            QgsApplication.instance().aboutToQuit.disconnect(self._quit)
        except Exception:
            pass
        if self.dock is not None:
            self.dock.stop()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        if self.action is not None:
            self.iface.removePluginMenu(MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None
