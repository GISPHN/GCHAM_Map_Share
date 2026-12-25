/* QGIS-Share タブレット画面 */
(function () {
  "use strict";
  var BASE = location.pathname.replace(/[^/]*$/, ""); // /m/<token>/
  var API = BASE + "api/";
  var meta = null;
  var checked = {};       // id -> true/false （レイヤ＝id、グループ＝"g:"+path）
  var byId = {};          // レイヤ情報
  var parentsOf = {};     // レイヤ id -> 親グループ key の配列
  var onMap = {};         // 地図に追加済みのレイヤ
  var filterOn = false;
  var pointScale = "1.6";   // 点の大きさ（小 1 / 中 1.6 / 大 2.2）。この端末だけの設定
  try { pointScale = localStorage.getItem("qs-ps") || "1.6"; } catch (e) {}
  var query = "";
  var storeKey = null;
  var openGroups = {};
  var $ = function (id) { return document.getElementById(id); };

  // ---------------- 地図
  var map = new maplibregl.Map({
    container: "map",
    style: { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#f2f0eb" } }] },
    center: [135.8, 34.5], zoom: 9, maxZoom: 19,
    attributionControl: { compact: true },
    dragRotate: false, pitchWithRotate: false, touchPitch: false
  });
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");

  var busy = 0;
  map.on("dataloading", function () { $("spinner").hidden = false; });
  map.on("idle", function () { $("spinner").hidden = true; });

  function attributionFor(url) {
    if (/openstreetmap/.test(url)) return "© OpenStreetMap contributors";
    if (/gsi\.go\.jp/.test(url)) return '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>';
    return "";
  }

  function effectiveVisible(id) {
    if (!checked[id]) return false;
    var ps = parentsOf[id] || [];
    for (var i = 0; i < ps.length; i++) if (!checked[ps[i]]) return false;
    return true;
  }

  function syncMap() {
    if (!meta) return;
    // 上から順の order を、下から順に重ねる
    var want = meta.order.filter(effectiveVisible);
    Object.keys(onMap).forEach(function (id) {
      if (want.indexOf(id) < 0) {
        map.removeLayer("L" + id); map.removeSource("S" + id); delete onMap[id];
      }
    });
    for (var i = want.length - 1; i >= 0; i--) {
      var id = want[i];
      var above = null;
      for (var j = i - 1; j >= 0; j--) if (onMap[want[j]]) { above = "L" + want[j]; break; }
      if (!onMap[id]) {
        var L = byId[id];
        var src;
        if (L.xyz) {
          src = { type: "raster", tiles: [L.xyz.url], tileSize: 256, minzoom: L.xyz.minzoom, maxzoom: Math.min(L.xyz.maxzoom, 19), attribution: attributionFor(L.xyz.url) };
        } else {
          var q = L.geom === "point" ? "?s=" + pointScale : "";
          src = { type: "raster", tiles: [location.origin + API + "tile/" + meta.version + "/" + id + "/{z}/{x}/{y}.png" + q], tileSize: 256, maxzoom: 19 };
        }
        map.addSource("S" + id, src);
        map.addLayer({ id: "L" + id, type: "raster", source: "S" + id, paint: { "raster-opacity": L.opacity == null ? 1 : L.opacity, "raster-fade-duration": 150 } }, above || undefined);
        onMap[id] = true;
      } else if (above) {
        map.moveLayer("L" + id, above);
      }
    }
    var n = want.length;
    $("layersBadge").textContent = n;
    $("onCount").textContent = n;
    save();
  }

  // ---------------- 保存（この端末だけ）
  function save() {
    if (!storeKey) return;
    try {
      var c = map.getCenter();
      localStorage.setItem(storeKey, JSON.stringify({ checked: checked, open: openGroups, view: [c.lng, c.lat, map.getZoom()] }));
    } catch (e) { /* 保存できなくても動作は続ける */ }
  }
  map.on("moveend", save);

  // ---------------- レイヤ一覧
  function indexTree(items, path, parents) {
    items.forEach(function (it, i) {
      if (it.kind === "group") {
        var key = "g:" + path + "/" + it.name + "#" + i;
        it.key = key;
        checked[key] = it.visible;
        if (it.expanded && openGroups[key] === undefined) openGroups[key] = it.expanded && parents.length === 0;
        indexTree(it.children, path + "/" + it.name + "#" + i, parents.concat([key]));
      } else {
        byId[it.id] = it;
        parentsOf[it.id] = parents;
        checked[it.id] = it.visible;
      }
    });
  }

  function defaultsOf(items, out) {
    items.forEach(function (it) {
      if (it.kind === "group") { out[it.key] = it.visible; defaultsOf(it.children, out); }
      else out[it.id] = it.visible;
    });
    return out;
  }

  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function hl(name) {
    if (!query) return esc(name);
    var i = name.toLowerCase().indexOf(query.toLowerCase());
    if (i < 0) return esc(name);
    return esc(name.slice(0, i)) + "<mark>" + esc(name.slice(i, i + query.length)) + "</mark>" + esc(name.slice(i + query.length));
  }
  function matches(it) {
    if (it.kind === "layer") {
      if (filterOn && !effectiveVisible(it.id)) return false;
      if (query && it.name.toLowerCase().indexOf(query.toLowerCase()) < 0) return false;
      return true;
    }
    return it.children.some(matches);
  }
  function countLayers(it) {
    var tot = 0, on = 0;
    (function rec(xs) { xs.forEach(function (x) { if (x.kind === "group") rec(x.children); else { tot++; if (checked[x.id]) on++; } }); })(it.children);
    return [on, tot];
  }
  function geomLabel(L) {
    return { point: "点", line: "線", polygon: "面", raster: "画像" }[L.geom] || "";
  }

  function renderTree() {
    if (!meta) return;
    var html = [];
    var any = false;
    (function rec(items, dimmed) {
      items.forEach(function (it) {
        if (!matches(it)) return;
        any = true;
        if (it.kind === "group") {
          var cnt = countLayers(it);
          var open = openGroups[it.key] || !!query || filterOn;
          var d = dimmed || !checked[it.key];
          html.push('<div class="group' + (open ? " open" : "") + (d ? " dim" : "") + '">' +
            '<div class="grow"><button class="gname" data-g="' + esc(it.key) + '" aria-expanded="' + open + '"><span class="chev">▶</span><span class="gtext">' + hl(it.name) + '</span></button>' +
            '<span class="gcount' + (cnt[0] ? " has" : "") + '">' + cnt[0] + " / " + cnt[1] + '</span>' +
            '<button class="sw" role="switch" aria-label="' + esc(it.name) + 'をまとめて表示" aria-checked="' + !!checked[it.key] + '" data-k="' + esc(it.key) + '"></button></div>' +
            '<div class="gkids">');
          rec(it.children, d);
          html.push("</div></div>");
        } else {
          var icon = it.legend && it.legend.length ? '<img alt="" src="' + it.legend[0].icon + '">' : '<span class="r">' + (it.geom === "raster" ? "▦" : "■") + "</span>";
          var sub = geomLabel(it) + (it.count != null ? "・" + it.count.toLocaleString() + "件" : "");
          var leg = "";
          if (it.legend && it.legend.length > 1) {
            leg = '<div class="legend">' + it.legend.map(function (g) { return '<div><img alt="" src="' + g.icon + '"><span>' + esc(g.label) + "</span></div>"; }).join("") + "</div>";
            sub += ' ・<button class="legbtn" data-leg="1">凡例</button>';
          }
          var dd = dimmed && checked[it.id];
          html.push('<div class="lwrap' + (dd ? " dim" : "") + '"><div class="lrow"><button class="lmain" data-k="' + it.id + '">' +
            '<span class="licon">' + icon + '</span><span class="ltext"><span class="lname">' + hl(it.name) + '</span>' +
            '</span></button>' +
            '<button class="sw" role="switch" aria-label="' + esc(it.name) + 'を表示" aria-checked="' + !!checked[it.id] + '" data-k="' + it.id + '"></button></div>' +
            '<div class="lsub" style="margin:-8px 0 8px 60px">' + sub + (dd ? "（グループが非表示のため見えません）" : "") + "</div>" + leg + "</div>");
        }
      });
    })(meta.tree, false);
    if (!any) html.push('<div class="empty">' + (filterOn ? "表示中のレイヤはありません。<br>「すべて」から選んでください。" : "見つかりませんでした。") + "</div>");
    var tree = $("tree");
    var top = tree.scrollTop;
    tree.innerHTML = html.join("");
    tree.scrollTop = top;
  }

  $("tree").addEventListener("click", function (e) {
    var t = e.target.closest("button");
    if (!t) return;
    if (t.dataset.leg) { t.closest(".lwrap").classList.toggle("showleg"); return; }
    if (t.dataset.g) { openGroups[t.dataset.g] = !openGroups[t.dataset.g]; renderTree(); save(); return; }
    var k = t.dataset.k;
    if (!k) return;
    checked[k] = !checked[k];
    // グループ内のレイヤを付けたのに、グループが消えていたら一緒に付ける（はじめての人が迷わないように）
    if (checked[k] && byId[k]) (parentsOf[k] || []).forEach(function (p) { checked[p] = true; });
    syncMap(); renderTree();
  });

  $("search").addEventListener("input", function () { query = this.value.trim(); renderTree(); });
  function setTab(on) {
    filterOn = on;
    $("tabAll").setAttribute("aria-selected", !on);
    $("tabOn").setAttribute("aria-selected", on);
    renderTree();
  }
  $("tabAll").onclick = function () { setTab(false); };
  $("tabOn").onclick = function () { setTab(true); };

  function openPanel(open) {
    $("panel").hidden = !open;
    $("btnLayers").setAttribute("aria-expanded", open);
    $("btnLayers").style.display = open ? "none" : "";
    if (open) { $("info").hidden = true; renderTree(); }
  }
  $("btnLayers").onclick = function () { openPanel(true); hideHint(); };
  $("panelClose").onclick = function () { openPanel(false); };
  $("btnReset").onclick = function () {
    if (!confirm("レイヤの表示を、PCのQGISで保存した状態に戻しますか？")) return;
    checked = defaultsOf(meta.tree, {});
    syncMap(); renderTree();
  };
  // 点の大きさ
  function showPointScale() {
    Array.prototype.forEach.call($("psize").querySelectorAll("button"), function (b) {
      b.setAttribute("aria-pressed", b.dataset.s === pointScale);
    });
  }
  $("psize").addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b || b.dataset.s === pointScale) return;
    pointScale = b.dataset.s;
    try { localStorage.setItem("qs-ps", pointScale); } catch (err) {}
    // 点のレイヤだけ描き直す
    Object.keys(onMap).forEach(function (id) {
      if (byId[id] && byId[id].geom === "point") { map.removeLayer("L" + id); map.removeSource("S" + id); delete onMap[id]; }
    });
    showPointScale(); syncMap();
  });
  showPointScale();

  $("btnAllOff").onclick = function () {
    Object.keys(byId).forEach(function (id) { checked[id] = false; });
    syncMap(); renderTree();
  };

  // ---------------- ボタン
  $("btnZoomIn").onclick = function () { map.zoomIn(); };
  $("btnZoomOut").onclick = function () { map.zoomOut(); };
  function fitHome() { if (meta && meta.view) map.fitBounds([[meta.view[0], meta.view[1]], [meta.view[2], meta.view[3]]], { padding: 40, duration: 600 }); }
  $("btnHome").onclick = fitHome;

  var geoMarker = null, watchId = null;
  $("btnLocate").onclick = function () {
    var b = this;
    if (watchId != null) {
      navigator.geolocation.clearWatch(watchId); watchId = null; b.classList.remove("on");
      if (geoMarker) { geoMarker.remove(); geoMarker = null; }
      return;
    }
    if (!navigator.geolocation) { alert("この端末では現在地を使えません。"); return; }
    b.classList.add("on");
    var first = true;
    watchId = navigator.geolocation.watchPosition(function (p) {
      var ll = [p.coords.longitude, p.coords.latitude];
      if (!geoMarker) {
        var el = document.createElement("div");
        el.style.cssText = "width:22px;height:22px;border-radius:50%;background:#1a73e8;border:4px solid #fff;box-shadow:0 0 0 2px rgba(26,115,232,.4),0 2px 6px rgba(0,0,0,.4)";
        geoMarker = new maplibregl.Marker({ element: el }).setLngLat(ll).addTo(map);
      } else geoMarker.setLngLat(ll);
      if (first) { map.easeTo({ center: ll, zoom: Math.max(map.getZoom(), 15) }); first = false; }
    }, function (err) {
      b.classList.remove("on"); watchId = null;
      alert("現在地を取得できませんでした。\n端末の設定で、このブラウザに位置情報の利用を許可してください。");
    }, { enableHighAccuracy: true, maximumAge: 10000 });
  };

  // ---------------- タップで場所の情報
  var tapMarker = null;
  // ダブルタップ（拡大）のときは情報を出さないよう、少し待ってから調べる
  var tapTimer = null;
  map.on("dblclick", function () { if (tapTimer) { clearTimeout(tapTimer); tapTimer = null; } });
  map.on("click", function (e) {
    if (tapTimer) clearTimeout(tapTimer);
    tapTimer = setTimeout(function () { tapTimer = null; identifyAt(e); }, 320);
  });
  function identifyAt(e) {
    if (!meta) return;
    var ids = meta.order.filter(function (id) { return effectiveVisible(id) && byId[id].identify; });
    var box = $("infoBody");
    $("info").hidden = false;
    if (!ids.length) {
      box.innerHTML = '<p class="none">情報を表示できるレイヤが表示されていません。<br>「レイヤ」から表示するものを選んでください。</p>';
      return;
    }
    box.innerHTML = '<p class="none">調べています…</p>';
    if (tapMarker) tapMarker.remove();
    tapMarker = null;
    var url = API + "identify?layers=" + ids.join(",") + "&lng=" + e.lngLat.lng + "&lat=" + e.lngLat.lat + "&z=" + map.getZoom() + "&s=" + pointScale;
    fetch(url).then(function (r) { return r.json(); }).then(function (res) {
      if (!res.length) { box.innerHTML = '<p class="none">この場所には情報がありません。<br>点や線の近くをタップしてみてください。</p>'; return; }
      // 選ばれた点（いちばん近い点）に印を付ける。面だけのときはタップした場所に付ける
      var at = null;
      res.some(function (g) { return g.features.some(function (f) { if (f.at) { at = f.at; return true; } return false; }); });
      tapMarker = new maplibregl.Marker({ color: "#d9480f", scale: .8 }).setLngLat(at || e.lngLat).addTo(map);
      box.innerHTML = res.map(function (g) {
        return g.features.map(function (f, i) {
          var rows = f.attrs.filter(function (kv) { return kv[1] !== ""; }).map(function (kv) { return "<tr><td>" + esc(kv[0]) + "</td><td>" + esc(kv[1]) + "</td></tr>"; }).join("");
          var n = g.features.length > 1 ? "（近い順 " + (i + 1) + "/" + g.features.length + (g.total > g.features.length ? "・ほか" + (g.total - g.features.length) + "件" : "") + "）" : "";
          return '<div class="info-layer">' + esc(g.layer) + n + "</div><table>" + (rows || '<tr><td colspan="2">（項目なし）</td></tr>') + "</table>";
        }).join("");
      }).join("");
    }).catch(function () { box.innerHTML = '<p class="none">情報を取得できませんでした。通信状態を確認してください。</p>'; });
  }
  $("infoClose").onclick = function () { $("info").hidden = true; if (tapMarker) { tapMarker.remove(); tapMarker = null; } };

  // ---------------- はじめてのヒント
  function hideHint() { $("hint").hidden = true; try { localStorage.setItem("qs-hint", "1"); } catch (e) {} }
  $("hintOk").onclick = hideHint;

  // ---------------- 読み込みと更新の確認
  function banner(msg) { var b = $("banner"); if (msg) { b.textContent = msg; b.hidden = false; } else b.hidden = true; }

  function applyMeta(m, keepUser) {
    var saved = null;
    storeKey = "qs:" + m.title;
    try { saved = JSON.parse(localStorage.getItem(storeKey) || "null"); } catch (e) {}
    Object.keys(onMap).forEach(function (id) { map.removeLayer("L" + id); map.removeSource("S" + id); });
    onMap = {}; byId = {}; parentsOf = {};
    var prev = checked;
    checked = {};
    meta = m;
    if (saved && saved.open) openGroups = saved.open;
    indexTree(m.tree, "", []);
    var src = keepUser ? prev : (saved && saved.checked);
    if (src) Object.keys(checked).forEach(function (k) { if (k in src) checked[k] = src[k]; });
    document.title = m.title;
    $("title").textContent = m.title;
    syncMap();
    renderTree();
    return saved;
  }

  function load() {
    fetch(API + "meta").then(function (r) {
      if (!r.ok) throw new Error("not ready");
      return r.json();
    }).then(function (m) {
      banner("");
      var saved = applyMeta(m, false);
      if (saved && saved.view) map.jumpTo({ center: [saved.view[0], saved.view[1]], zoom: saved.view[2] });
      else if (m.view) map.fitBounds([[m.view[0], m.view[1]], [m.view[2], m.view[3]]], { padding: 40, duration: 0 });
      try { if (!localStorage.getItem("qs-hint")) $("hint").hidden = false; } catch (e) { $("hint").hidden = false; }
    }).catch(function () {
      banner("PC側で地図を準備しています。少し待ってから、もう一度開いてください。");
      setTimeout(load, 4000);
    });
  }

  var fails = 0;
  setInterval(function () {
    if (!meta) return;
    fetch(API + "version", { cache: "no-store" }).then(function (r) {
      if (r.status === 404) { banner("このURLは使えなくなりました。共有している人から新しいURLをもらってください。"); return null; }
      return r.json();
    }).then(function (v) {
      if (!v) return;
      fails = 0; banner("");
      if (v.version !== meta.version) {
        fetch(API + "meta").then(function (r) { return r.json(); }).then(function (m) {
          applyMeta(m, true);
          banner("PCで地図が更新されたので、最新の内容に切り替えました。");
          setTimeout(function () { banner(""); }, 4000);
        });
      }
    }).catch(function () {
      if (++fails >= 2) banner("PCとつながっていません。PCの電源と共有が続いているか確認してください。");
    });
  }, 15000);

  map.on("load", load);
})();
