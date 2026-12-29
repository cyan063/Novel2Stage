// Published games only. The workshop keeps its navigation and review hooks.
reader = (() => {
  const byId = id => document.getElementById(id);
  const stage = byId("stage-viewport");
  const root = document.body;
  const icons = {
    menu: "M3 6h18M3 12h18M3 18h18",
    muted: "M3 9h4l5-4v14l-5-4H3zM16 10l5 5m0-5-5 5",
    sound: "M3 9h4l5-4v14l-5-4H3zM16 9q3 3 0 6m3-9q6 6 0 12",
    close: "M5 5l14 14M5 19 19 5",
    book: "M12 7C9 4 5 4 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 2v13",
    back: "M15 5l-7 7 7 7",
    next: "M9 5l7 7-7 7",
    history: "M3 11a9 9 0 1 1 2 7M3 4v7h6m3-4v6l4 2",
    save: "M5 3h11l4 4v14H4V3h1m3 0v6h8V3M8 21v-7h8v7",
    auto: "M6 4l13 8-13 8z",
    skip: "M3 6l8 6-8 6zM12 6l8 6-8 6z",
    hide: "M3 3l18 18M9 5q7-2 13 7l-3 4M5 7l-3 5q6 9 14 6M9 9a4 4 0 0 0 6 6"
  };
  const icon = name => '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="' + icons[name] + '"/></svg>';
  // Only fixed interface text goes into this template. Story strings use textContent.
  root.insertAdjacentHTML("beforeend", `
    <div id="folio">${icon("book")}<span></span></div>
    <nav id="corners" aria-label="游戏菜单">
      <button id="sound" aria-label="声音"></button>
      <button id="open-menu" title="菜单 (Esc)" aria-label="菜单" aria-haspopup="dialog">${icon("menu")}</button>
    </nav>
    <nav id="dock" aria-label="阅读操作"></nav>
    <dialog id="preferences" aria-labelledby="pref-heading">
      <header><h2 id="pref-heading">阅读设置</h2>
        <button id="dismiss" aria-label="关闭">${icon("close")}</button></header>
      <div id="modes" role="group" aria-label="阅读模式">
        <button data-view="stage">剧场</button><button data-view="lite">轻演出</button>
        <button data-view="text">纯文字</button>
      </div>
      <div id="settings-rows"></div>
      <div id="library-actions">
        <button id="menu-log">剧情回看</button><button id="menu-save">存档与读档</button>
        <button id="menu-album" hidden>相册</button>
      </div>
      <footer><button id="restart">从头开始</button>
        <button id="hide">${icon("hide")}隐藏画面 · H</button></footer>
    </dialog>
    <dialog id="album" aria-label="已读画面">
      <header><h2>已读画面</h2><button id="album-close" aria-label="关闭相册">${icon("close")}</button></header>
      <div id="collection"></div>
    </dialog>
    <div id="notice" role="status" hidden></div>
    <div id="loading" role="status"><span>正在打开作品…</span><button hidden>重新加载</button></div>
    <dialog id="privacy" aria-label="已暂停"><button aria-label="继续阅读" title="继续阅读 (H)">继续阅读</button></dialog>
  `);
  const sheet = byId("preferences"), curtain = byId("privacy"), loading = byId("loading");
  const dock = byId("dock"), fields = byId("settings-rows");
  const paper = document.createElement("article");
  paper.id = "paper";
  stage.append(paper);
  const controls = [["prev","back","上句"], ["backlog","history","回看"], ["compare","book","原著"],
    ["auto","auto","自动"],
    ["skip","skip","快进"], ["save","save","存档"], ["next","next","下句"]];
  for (const [id, glyph, name] of controls) {
    const button = byId("btn-" + id);
    button.textContent = name;
    button.setAttribute("aria-label", name);
    const wrap = document.createElement("span");
    wrap.innerHTML = icon(glyph);
    wrap.append(button);
    dock.append(wrap);
  }
  for (const [id, name] of [["btn-track","阅读模式 · V"], ["performance-speed","显字速度"],
      ["auto-speed","自动翻页"], ["chk-reduce-effects","光敏保护"], ["chk-head-mood-motion","头顶情绪动效"]]) {
    const row = document.createElement("label");
    row.textContent = name;
    row.append(byId(id));
    fields.append(row);
  }
  byId("toolbar").hidden = true;
  byId("scene-select").remove();
  document.querySelector("#save-modal strong").textContent = "存档与读档";
  const get = key => { try { return localStorage.getItem("n2s:" + key); } catch { return null; } };
  const set = (key, value) => { try { localStorage.setItem("n2s:" + key, value); } catch {} };
  const modes = ["stage", "lite", "text"];
  let mode = modes.includes(get("view")) ? get("view") : "stage";
  let muted = get("sound") !== "on";
  let busy = true, ended = false, pausedAt = null, suspendedMs = 0, lastSave = null;
  let toastTimer, dockTimer, previewTimer, previousFocus, preserveOldSave = false;
  let storageWarned = false;
  const chunks = new Map(), seen = new Set();
  const album = byId("album");

  function notify(message) {
    const el = byId("notice");
    el.textContent = message;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
  }

  function revealDock() {
    root.classList.remove("quiet");
    clearTimeout(dockTimer);
    dockTimer = setTimeout(() => root.classList.add("quiet"), 4500);
  }

  function updateSound() {
    const button = byId("sound");
    button.innerHTML = icon(muted ? "muted" : "sound");
    button.title = (muted ? "开启声音" : "静音") + " (M)";
    button.setAttribute("aria-label", button.title);
  }

  function paintPage() {
    if (mode !== "text") return;
    paper.replaceChildren();
    const title = document.createElement("h2");
    title.textContent = currScene.title || pkg.manifest.title;
    paper.append(title);
    const before = backlog.length - (currentReadingPage?.length || 0);
    for (const item of backlog.slice(Math.max(0, before - 12), before)) {
      if (item.scene_id !== currScene.id) continue;
      const paragraph = document.createElement("p");
      const line = historyText(item);
      if (!line) continue;
      paragraph.textContent = (item.speaker ? item.speaker + "　" : "") + line;
      paragraph.className = "previous";
      paper.append(paragraph);
    }
    if (activeItemPopup) {
      const item = document.createElement("small");
      item.textContent = [activeItemPopup.label, activeItemPopup.desc].filter(Boolean).join(" · ");
      paper.append(item);
    }
    if (currentReadingPage && !activeChoiceBlock) {
      const speaker = byId("speaker-label").textContent;
      if (speaker && currentReadingPage[0].layout !== "center") {
        const el = document.createElement("strong");
        el.textContent = speaker;
        paper.append(el);
      }
      const text = document.createElement("p");
      text.textContent = currentReadingPage.map(displayBlockText).join("");
      paper.append(text);
    }
    if (ended) {
      const end = document.createElement("strong");
      end.textContent = "全剧终";
      paper.append(end);
    }
    const current = paper.querySelector("p:not(.previous)");
    paper.scrollTop = current ? Math.min(paper.scrollHeight, current.offsetTop - paper.clientHeight * .23) : 0;
  }

  function applyMode() {
    root.dataset.view = mode;
    for (const button of sheet.querySelectorAll("[data-view]")) {
      button.setAttribute("aria-pressed", String(button.dataset.view === mode));
    }
    syncMotionPreference();
    if (!currScene) return;
    if (readingPerformance) settlePerformance(readingPerformance);
    const focus = document.querySelector("#char-layer .focused")?.dataset.charId;
    renderItemPopupAndCgState();
    renderStage(focus, null, null);
    if (activeChoiceBlock) renderChoiceOverlay(activeChoiceBlock);
    else if (!ended) refreshCurrentReadingTrackText();
    paintPage();
  }

  function syncPause() {
    const paused = document.hidden || sheet.open || album.open || curtain.open || !!document.querySelector(".modal-backdrop.open");
    if (paused === (pausedAt !== null)) return;
    const now = performance.now();
    if (paused) pausedAt = now;
    else {
      suspendedMs += now - pausedAt;
      pausedAt = null;
    }
    root.classList.toggle("paused", paused);
    pauseStageTimer(paused);
    syncBgm();
    stageFx.sync();
    if (paused) {
      cancelAnimationFrame(headBubbleFrame);
      syncHeadBubbleMotion();
    } else {
      if (readingPerformance?.resumeFrame) {
        readingPerformance.frame = requestAnimationFrame(readingPerformance.resumeFrame);
        readingPerformance.resumeFrame = null;
      }
      if (resumeEntrance) {
        entranceFrame = requestAnimationFrame(resumeEntrance);
        resumeEntrance = null;
      }
      if (reader.resumeNext) {
        const restore = reader.resumeNext === "restore";
        reader.resumeNext = false;
        stepForward(restore);
      }
      if (currentReadingPage && !ended && !activeChoiceBlock && mode !== "text") {
        showHeadBubble(currentReadingPage[0], document.querySelector("#char-layer .focused")?.dataset.charId);
      }
      revealDock();
    }
  }

  function showPanel(kind, open) {
    const modal = byId(kind + "-modal");
    if (open) {
      previousFocus = document.activeElement;
      if (kind === "backlog") renderBacklogModal();
      else renderSaveModal();
      modal.setAttribute("role", "dialog");
      modal.setAttribute("aria-modal", "true");
      modal.setAttribute("aria-label", kind === "save" ? "存档与读档" : "剧情回看");
    }
    modal.classList.toggle("open", open);
    for (const el of [stage, dock, byId("corners")]) el.inert = open;
    if (open) byId("btn-close-" + kind).focus();
    else previousFocus?.focus();
    syncPause();
  }

  function toggleHidden() {
    if (curtain.open) curtain.close();
    else {
      if (sheet.open) sheet.close();
      curtain.showModal();
    }
    syncPause();
  }

  function failed(error, retry) {
    console.error(error);
    busy = true;
    loading.hidden = false;
    loading.querySelector("span").textContent = "内容加载失败，请检查网络后重试";
    const button = loading.querySelector("button");
    button.hidden = false;
    button.onclick = retry;
    button.focus();
  }

  async function fetchScene(sid) {
    const stub = scenes[sid];
    if (stub?.blocks) return stub;
    if (!stub?.chunk) throw new Error("找不到场景 " + sid);
    const url = stub.chunk;
    if (!chunks.has(url)) {
      chunks.set(url, fetch(url).then(async response => {
        if (!response.ok) throw new Error("章节加载失败 " + response.status);
        const data = await response.json();
        for (const [id, scene] of Object.entries(data)) {
          if (scenes[id]?.chunk === url && scene.id === id && Array.isArray(scene.blocks)) scenes[id] = scene;
        }
      }).finally(() => chunks.delete(url)));
    }
    await chunks.get(url);
    if (!scenes[sid]?.blocks) throw new Error("章节内容不完整");
    return scenes[sid];
  }

  async function load(sid, proceed) {
    busy = true;
    loading.querySelector("button").hidden = true;
    loading.querySelector("span").textContent = "正在载入下一幕…";
    const timer = setTimeout(() => { loading.hidden = false; }, 180);
    try {
      await fetchScene(sid);
    } catch (error) {
      failed(error, () => load(sid, proceed));
      return;
    } finally {
      clearTimeout(timer);
    }
    loading.hidden = true;
    busy = false;
    return proceed();
  }

  function sceneChanged(scene) {
    ended = false;
    root.classList.remove("ended");
    clearTimeout(previewTimer);
    if (mode === "text" || navigator.connection?.saveData) return;
    previewTimer = setTimeout(async () => {
      if (currScene !== scene || reader.blocked || mode === "text") return;
      const edge = scene.next?.find(e => evaluateCondition(e.condition));
      if (!edge?.to || scene.blocks.some(b => b.type === "choice")) return;
      let next;
      try { next = await fetchScene(edge.to); } catch { return; } // Actual navigation offers retry.
      if (currScene !== scene || mode === "text" || reader.blocked) return;
      for (const b of next.blocks) {
        if (isTextBlock(b) || b.type === "choice") break;
        if (b.condition) continue;
        if (b.command === "background") warmImage(assetMap[b.asset], "low");
        if (b.command === "show" && !b.backstage && !b.extensions?.["n2s.anonymous"]) {
          warmImage(resolvePortraitAsset(b.character, {
            expression: b.expression, variant: b.variant || next.character_variants?.[b.character] || "default"
          }), "low");
        }
      }
    }, 1400);
  }

  function checkpoint() {
    ended = false;
    root.classList.remove("ended");
    document.querySelector("#folio span").textContent = currScene.title || pkg.manifest.title;
    lastSave = createSaveData();
    if (!preserveOldSave) writeSlot("auto", lastSave);
    for (const id of [eventCgActive && currentBg, activeItemPopup?.asset]) {
      if (collectible(id) && !seen.has(id)) {
        seen.add(id);
        byId("menu-album").hidden = false;
        writeSlot("album", [...seen]);
      }
    }
    byId("btn-prev").disabled = historyStack.length < 2;
    root.classList.toggle("choosing", !!activeChoiceBlock);
    paintPage();
  }

  function collectible(id) {
    return hasIllustration(id) && ["cg", "item"].includes(assetMap[id].kind);
  }

  byId("menu-album").onclick = () => {
    const grid = byId("collection");
    grid.replaceChildren();
    for (const id of seen) {
      const button = document.createElement("button");
      const image = new Image();
      image.loading = "lazy";
      image.alt = (assetMap[id].kind === "cg" ? "插画 " : "信物 ") + (grid.childElementCount + 1);
      image.src = assetRoot + assetMap[id].file;
      button.append(image);
      button.onclick = () => {
        const zoomed = button.classList.toggle("zoomed");
        grid.classList.toggle("zoom", zoomed);
        button.setAttribute("aria-pressed", String(zoomed));
      };
      grid.append(button);
    }
    sheet.close();
    album.showModal();
    syncPause();
  };
  byId("album-close").onclick = () => album.close();
  album.onclose = () => {
    byId("collection").classList.remove("zoom");
    byId("collection").replaceChildren();
    syncPause();
  };

  async function start() {
    document.title = pkg.manifest.title || "Novel2Stage";
    byId("chk-reduce-effects").checked = get("reduce") === "on";
    applyMode();
    updateSound();
    syncTrackButtonLabel();
    revealDock();
    busy = false;
    loading.hidden = true;
    syncPause();
    const collection = readSlot("album");
    if (Array.isArray(collection)) for (const id of collection) if (collectible(id)) seen.add(id);
    byId("menu-album").hidden = !seen.size;
    const save = readSlot("auto");
    if (save) {
      const resumed = await loadSaveData(save);
      if (resumed !== false) {
        if (resumed) notify("已继续上次的进度");
        return;
      }
      preserveOldSave = true;
      notify("旧进度无法定位，已保留原自动档。可手动保存或从头开始");
    }
    loadScene(pkg.manifest.entry_scene);
  }

  byId("sound").onclick = () => {
    muted = !muted;
    set("sound", muted ? "off" : "on");
    updateSound();
    syncBgm();
  };
  byId("open-menu").onclick = () => {
    if (busy) return;
    sheet.showModal();
    syncPause();
  };
  byId("dismiss").onclick = () => sheet.close();
  sheet.onclick = e => {
    const rect = sheet.getBoundingClientRect();
    if (e.target === sheet && (e.clientX < rect.left || e.clientX > rect.right ||
        e.clientY < rect.top || e.clientY > rect.bottom)) sheet.close();
  };
  sheet.onclose = syncPause;
  curtain.onclose = syncPause;
  curtain.querySelector("button").onclick = toggleHidden;
  byId("hide").onclick = toggleHidden;
  for (const [button, panel] of [["menu-log","backlog"], ["menu-save","save"]]) {
    byId(button).onclick = () => { sheet.close(); showPanel(panel, true); };
  }
  byId("restart").onclick = () => {
    if (!confirm("从头开始将重置自动进度，手动存档会保留。继续吗？")) return;
    sheet.close();
    reader.resumeNext = false;
    stopAutoAndSkip();
    syncPause();
    preserveOldSave = false;
    variables = {};
    historyStack = [];
    backlog = [];
    currentReadingPage = null;
    currentBg = currentBgm = currentAmbient = null;
    explorationAreas.clear();
    syncBgm();
    loadScene(pkg.manifest.entry_scene);
  };
  for (const button of sheet.querySelectorAll("[data-view]")) {
    button.onclick = () => {
      mode = button.dataset.view;
      set("view", mode);
      applyMode();
    };
  }
  byId("chk-reduce-effects").addEventListener("change", e => {
    set("reduce", e.target.checked ? "on" : "off");
  });
  for (const id of ["performance-speed","auto-speed"]) {
    const control = byId(id);
    const saved = get(id);
    if ([...control.options].some(opt => opt.value === saved)) control.value = saved;
    control.onchange = () => {
      set(id, control.value);
      if (id === "auto-speed" && autoTimer) {
        clearInterval(autoTimer);
        autoTimer = null;
        playbackButton("auto", false);
      }
    };
  }
  for (const kind of ["save", "backlog"]) {
    byId("btn-" + kind).onclick = () => showPanel(kind, true);
    byId("btn-close-" + kind).onclick = () => showPanel(kind, false);
    byId(kind + "-modal").onclick = e => {
      if (e.target === e.currentTarget) showPanel(kind, false);
    };
  }
  let revealOnly = false;
  stage.addEventListener("pointerdown", e => {
    revealOnly = !activeChoiceBlock && root.classList.contains("quiet") &&
      e.clientY >= dock.getBoundingClientRect().top;
  });
  stage.addEventListener("click", e => {
    if (revealOnly && e.detail) e.stopImmediatePropagation();
    revealOnly = false;
  }, true);
  for (const event of ["pointermove","pointerdown","focusin"]) document.addEventListener(event, revealDock);
  document.addEventListener("visibilitychange", syncPause);
  window.addEventListener("keydown", e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    const modal = document.querySelector(".modal-backdrop.open");
    if (e.code === "KeyH" && !e.repeat) toggleHidden();
    else if (curtain.open || busy || album.open) return;
    else if (e.code === "KeyM" && !e.repeat) byId("sound").click();
    else if (e.code === "Escape") {
      if (sheet.open) sheet.close();
      else if (modal) showPanel(modal.id.split("-")[0], false);
      else byId("open-menu").click();
    } else if (sheet.open) return;
    else if (modal) {
      if (e.code === (modal.id === "backlog-modal" ? "KeyB" : "KeyS")) showPanel(modal.id.split("-")[0], false);
      else return;
    } else if (e.code === "KeyB") showPanel("backlog", true);
    else if (e.code === "KeyS") showPanel("save", true);
    else return;
    e.preventDefault();
  }, true);

  return {
    start, load, sceneChanged, checkpoint, notify, failed, syncPause, showPanel, paintPage,
    storageWarning() {
      if (!storageWarned) notify("本机存储不可用，进度可能无法保存。请检查浏览器设置和剩余空间");
      storageWarned = true;
    },
    get mode() { return mode; },
    get ended() { return ended; },
    get muted() { return muted; },
    get paused() { return pausedAt !== null; },
    get blocked() { return busy || this.paused; },
    get lastSave() { return lastSave; },
    clock(t) { return (pausedAt ?? t) - suspendedMs; },
    finish() {
      ended = true;
      root.classList.add("ended");
      root.classList.remove("choosing");
      paintPage();
    }
  };
})();
