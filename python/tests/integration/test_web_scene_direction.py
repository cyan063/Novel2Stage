"""Exercise directed reading pages in the unmodified Web player rendering loop."""

import hashlib
import html
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from n2s.core.library_convention import recorded_voice_mod_dir
from n2s.player import web
from n2s.player.archive import pack_storypack


@pytest.mark.parametrize("window_size", ["1280,800", "390,844", "844,390"])
def test_web_reading_pages_and_listener_focus(tmp_path: Path, window_size: str) -> None:
    fixture = """
    const n = (id, previous) => ({
      type: "narration", id, text: id,
      extensions: previous ? {"n2s.direction": {join_previous: previous}} : {}
    });
    const blocks = [
      {type: "command", command: "show", character: "a", position: "L1"},
      {type: "command", command: "show", character: "b", position: "R1", expression: "sad"},
      {type: "dialogue", id: "d", text: "hello", speaker: "a", expression: "angry",
       action: "jump", extensions: {"n2s.direction": {focus: "b"}}},
      n("one"), n("two", "one"), n("inserted"), n("three", "two"),
      {type: "set", variable: "state", op: "=", value: true}, n("four", "three"),
      {type: "choice", id: "choice", options: [
        {id: "pick", text: "pick", blocks: [n("five"), n("six", "five")]}
      ]}, n("seven", "six"), {...n("conditional", "seven"), condition: "missing"},
      {type: "command", command: "move", character: "b", to_position: "SR"},
      {type: "dialogue", id: "end", text: "bye", speaker: "a",
       extensions: {"n2s.direction": {focus: "b"}}},
      {type: "command", command: "move", character: "b", to_position: "R1"},
      {type: "dialogue", id: "hidden", text: "who", speaker: "b", display_name_override: "？"},
      {type: "dialogue", id: "seek_hidden", text: "listen", speaker: "a",
       extensions: {"n2s.direction": {focus: "b"}}},
      {type: "dialogue", id: "reveal", text: "Bob", speaker: "b"},
      {type: "dialogue", id: "seek_known", text: "listen", speaker: "a",
       extensions: {"n2s.direction": {focus: "b"}}},
      {type: "effect", effect: "camera_push", params: {zoom: 1.2}},
      {type: "dialogue", id: "long", speaker: "a", display_name_override: "陌生的成年女性",
       delivery: "shout", text: "希望我们能好好相处，共同努力，同赴高考。".repeat(60)},
      {type: "thought", id: "short", speaker: "b", text: "明天见。"},
      {type: "command", command: "act", character: "b", action: "turn_away",
       extensions: {"n2s.stage_pause": 0.45}}, n("after_click"),
      {type: "command", command: "wait", duration: 0.4}, n("after_timer"),
      {type: "command", command: "wait", duration: 1}, n("after_skip")
    ];
    const fixture = {manifest: {entry_scene: "s", package_id: "test"}, scenes: {
      s: {id: "s", title: "scene", timeline: "present", blocks}
    }, characters: [{id: "a", display_name: "Alice"}, {id: "b", display_name: "Bob"}]};
    fixture.manifest.extensions = {ui_theme: {components: {dialogue: {bg: "#24334a"}}}};
    window.fetch = async (url, settings) => {
      if (url === "/api/package") return Response.json(fixture);
      const save = JSON.parse(settings.body);
      return Response.json({scene_id: "s", block_index: save.block_index_hint});
    };
    """
    checks = """
    const check = (ok, message) => { if (!ok) throw new Error(message); };
    const click = id => document.getElementById(id).click();
    const line = () => document.getElementById("dialogue-text").textContent;
    const box = document.getElementById("dialogue-box");
    const bounds = () => JSON.stringify(box.getBoundingClientRect());
    const initialBounds = bounds();
    const nativeLeft = {file: "sprite.png", extensions: {portrait_facing: "left"}};
    check(!flipsPortrait(nativeLeft, {facing:"left"})
          && flipsPortrait(nativeLeft, {facing:"right"}),
          "native portrait orientation");
    check(getComputedStyle(box).backgroundColor === "rgb(36, 51, 74)", "dialogue theme");
    const focus = () => document.querySelector("#char-layer .focused")?.dataset.charId;
    check(focus() === "b" && onStage.b.expression === "sad", "listener identity and expression");
    check(document.querySelector(".act-jump").dataset.charId === "a", "action attribution");
    check(document.getElementById("speaker-label").textContent === "Alice", "speaker name");
    click("btn-next");
    check(line() === "onetwo", "grouped page");
    const saved = createSaveData();
    check(saved.block_id === "one" && saved.block_index_hint === 3, "save page head");
    check(backlog.slice(-2).map(b => b.block_id).join() === "one,two", "individual backlog");
    click("btn-next");
    check(line() === "inserted", "mod insert");
    click("btn-prev");
    check(line() === "onetwo", "grouped history");
    await loadSaveData(saved);
    check(line() === "onetwo", "grouped resume");
    jumpToSceneBlock("s", "two");
    check(currBlockId === "two" && line() === "two", "exact middle anchor");
    click("btn-next"); click("btn-next");
    check(line() === "three", "mismatched predecessor");
    click("btn-next");
    check(line() === "four" && variables.state === true, "set barrier");
    click("btn-next"); selectChoiceOption(0);
    check(line() === "fivesix", "inline page");
    const inlineSave = createSaveData();
    click("btn-next");
    check(line() === "seven", "inline gather barrier");
    await loadSaveData(inlineSave);
    check(line() === "fivesix" && currBlockId === "five", "inline resume");
    jumpToSceneBlock("s", "six");
    check(line() === "six" && currBlockId === "six", "inline backlog anchor");
    click("btn-prev");
    check(line() === "fivesix" && currBlockId === "five", "inline page head on rewind");
    click("btn-next"); click("btn-next");
    check(line() === "bye" && focus() === "a", "conditional boundary and offstage fallback");
    const waiting = () => document.querySelector('#char-layer [data-char-id="b"]');
    check(waiting().hidden && waiting().offsetWidth === 0, "no offstage pixels");
    click("btn-next"); click("btn-next");
    check(currBlockId === "seek_hidden" && focus() === "a" && onStage.b.anonymous,
          "anonymous listener is visible without a camera cut");
    check(!waiting().hidden && waiting().offsetWidth > 0, "visible anonymous portrait returns");
    click("btn-next"); click("btn-next");
    check(currBlockId === "seek_known" && focus() === "b" && !onStage.b.anonymous,
          "revealed listener");
    jumpToSceneBlock("s", "seek_hidden");
    check(focus() === "a" && onStage.b.anonymous, "replay protects the listener");
    jumpToSceneBlock("s", "seek_known");
    check(focus() === "b", "replay reveal");
    const stage = document.getElementById("stage");
    stage.style.transition = "none";
    const beforeZoom = stage.getBoundingClientRect().width;
    click("btn-next");
    check(stage.getBoundingClientRect().width > beforeZoom, "camera push on the scene");
    check(currBlockId === "long", "expected long dialogue");
    check(bounds() === initialBounds, `panel moved from ${initialBounds} to ${bounds()}`);
    const text = document.getElementById("dialogue-text");
    text.scrollTop = text.scrollHeight;
    check(text.scrollTop > 0, "long dialogue must scroll inside the panel");
    click("btn-next");
    check(currBlockId === "short" && bounds() === initialBounds && text.scrollTop === 0,
          "short thought must open at the top of the same panel");
    click("btn-next");
    check(stagePauseTimer !== null && currBlockId !== "after_click", "wait holds the next line");
    check(getComputedStyle(box).visibility === "hidden" && focus() === "b", "silent reaction");
    click("btn-next");
    check(stagePauseTimer === null && currBlockId === "after_click", "click cancels wait");
    check(getComputedStyle(box).visibility === "visible", "click restores dialogue");
    click("btn-next");
    await new Promise(resolve => setTimeout(resolve, 410));
    check(currBlockId === "after_timer", "wait advances on its own");
    click("btn-skip"); click("btn-next"); click("btn-skip");
    check(stagePauseTimer === null && currBlockId === "after_skip", "skip bypasses wait");

    const shared = {kind:"portrait", file:"sample.png",
                    request:{character:"a", expression:"neutral"}};
    assetMap.shared = shared;
    charMap.b.asset_ids = {neutral:"shared"};
    const masked = () => resolvePortraitAsset("b", {anonymous:true});
    check(!masked(), "A one-sided portrait link is not shared");
    charMap.a.asset_ids = {neutral:"shared"};
    check(masked() === shared, "Both cards authorize the same anonymous portrait");
    shared.request.variant = "later";
    check(!masked(), "Anonymous sharing cannot reveal a later outfit");
    delete assetMap.shared;
    delete charMap.a.asset_ids;
    delete charMap.b.asset_ids;
    const intro = "p_000003.s02";
    Object.assign(charMap.b, {first_named_segment_id: intro, default_anonymous_label: "灰衣人"});
    const refs = segment => [{segment, match:"exact"}];
    const show = {type:"command", command:"show", character:"b", position:"L1"};
    const known = () => mapPeople({extensions:{character_id:"b"}})[0].known;
    const name = () => document.getElementById("speaker-label").textContent;
    const hidden = () => document.querySelector('#char-layer [data-char-id="b"]').hidden;
    scenes.s.blocks = [
      {...n("before_intro"), source_refs:refs("p_000003.s01")},
      {...show, extensions:{"n2s.anonymous":true}},
      {type:"dialogue", id:"intro", speaker:"b", text:"我是Bob。", source_refs:refs(intro)},
      show,
      {type:"dialogue", id:"known", speaker:"b", text:"进去吧。", source_refs:refs("p_000003.s04")}
    ];
    loadScene("s");
    click("btn-next");
    check(!hidden() && !known() && name() === "灰衣人", "intro starts anonymously");
    const maskedSave = createSaveData();
    click("btn-skip"); click("btn-next"); click("btn-skip");
    check(!hidden() && known() && name() === "Bob", "skip reveals after line");
    click("btn-prev");
    check(!hidden() && !known() && name() === "灰衣人", "restore anonymous portrait and name");
    jumpToSceneBlock("s", "before_intro");
    check(!known(), "stale backlog cannot reveal offstage names");
    jumpToSceneBlock("s", "known");
    check(known() && !hidden(), "jump to later turn");
    await loadSaveData(maskedSave);
    check(!hidden() && !known() && name() === "灰衣人", "load on introduction");
    scenes.next = {id:"next", title:"next", blocks:[
      {...n("later"), source_refs:refs("p_000004.s01")}
    ]};
    loadScene("next");
    check(known(), "chapter change after the introduction");
    """
    probe = (
        web.load_player_html()
        .decode()
        .replace(
            "    init();",
            fixture
            + "\ninit().then(async () => {\n"
            + checks
            + '\ndocument.body.dataset.result = "ok";'
            + "}).catch(error => document.body.dataset.result = error.stack);",
        )
    )
    page = tmp_path / "player.html"
    page.write_text(probe, encoding="utf-8")
    _check_browser(tmp_path, page.as_uri(), window_size)


_FRAME_CLOCK = """
    let now = 0, frameId = 0;
    const frames = new Map();
    Object.defineProperty(performance, "now", {value: () => now});
    window.requestAnimationFrame = cb => { frames.set(++frameId, cb); return frameId; };
    window.cancelAnimationFrame = id => frames.delete(id);
    function advance(ms) {
      now += ms;
      const callbacks = Array.from(frames.values());
      frames.clear();
      callbacks.forEach(cb => cb(now));
    }
"""


@pytest.mark.parametrize("screen", [None, "360,800", "640,400"])
def test_web_reversible_reading_tracks(tmp_path: Path, screen: str | None) -> None:
    published = screen is not None
    blocks = (Path(__file__).parent / "fixtures/reading_tracks.json").read_text(encoding="utf-8")
    script = """
    const check = (c, msg) => { if (!c) throw Error(msg); };
    const byId = id => document.getElementById(id);
    const original = () => window.dispatchEvent(new KeyboardEvent("keydown",
        {code:"KeyV", shiftKey:true, cancelable:true}));
    const fixture = {manifest:{title:"Test", package_id:"p", entry_scene:"s",
        extensions:{"n2s.adaptation_mode":"stage_brief"}},scenes:{s:{id:"s",title:"Act",blocks:lines}}};
    window.fetch = async (url, opts) => Response.json(url === "/api/resolve-save"
      ? {scene_id:"s",block_index:JSON.parse(opts.body).block_index_hint} : fixture);
    localStorage.clear();
    byId("performance-speed").value="0";
    init().then(async () => {
      check(readingTrack === "stage_brief", "read package preference");
      stepForward();
      check(silentPage && stagePauseTimer && byId("dialogue-box").style.display === "none",
            "silent beat");
      const preferred = localStorage.getItem("n2s:reading-track");
      byId("btn-compare").click();
      for (const opt of [{repeat:true},{isComposing:true}]) {
        window.dispatchEvent(new KeyboardEvent("keydown",{code:"KeyV",shiftKey:true,...opt}));
        check(readingTrack === "faithful", "ignore held and composed keys");
      }
      if (reader) {
        let edge = 0;
        for (const b of byId("dock").querySelectorAll("button")) {
          const r=b.getBoundingClientRect();
          check(r.left>=edge && r.right<=innerWidth && b.scrollWidth<=b.clientWidth,
                "dock overflow " + b.id + " at " + innerWidth);
          edge=r.right;
        }
      }
      check(byId("btn-compare").textContent==="返回" &&
        localStorage.getItem("n2s:reading-track")===preferred, "temporary comparison");
      original();
      check(silentPage && currBlockId==="light", "return to the same beat");
      original();
      check(!stagePauseTimer && byId("dialogue-text").textContent === lines[1].text,
            "see original mid-beat");
      byId("btn-track").click();
      check(readingTrack === "stage_condensed" && !silentPage, "condensed keeps narration");
      byId("btn-track").click();
      if (reader) {
        document.querySelector('[data-view="text"]').click();
        check(!silentPage && byId("paper").textContent.includes(lines[1].text),
            "paper keeps stage context");
        document.querySelector('[data-view="stage"]').click();
      }
      check(silentPage, "stage beat restored");
      await new Promise(resolve => setTimeout(resolve, 950));
      check(currBlockId === "bridge" && blockIdx === 4 && currentReadingPage.length === 2,
            "group timer");
      check(byId("dialogue-text").textContent === "一年后。预算耗尽。", "one summary");
      const save = createSaveData();
      const before = backlog.length;
      original();
      check(byId("dialogue-text").textContent === lines[2].text + lines[3].text, "complete source");
      byId("btn-compare").click();
      check(backlog.length === before && blockIdx === 4 &&
        readingTrack === "stage_brief", "return with no duplicate page");
      original();
      stepForward();
      check(performanceCues(currentReadingPage)[0].end === 7, "verbatim lead offsets cue");
      toggleReadingTrack(); toggleReadingTrack();
      stepForward();
      check(!silentPage && byId("dialogue-text").textContent === lines[5].text, "keep manual edit");
      stepBackward(); stepBackward(); stepBackward();
      check(currBlockId === "start" && !stagePauseTimer, "skip automatic beat on rollback");
      stepForward(); stepForward(); original(); stepBackward();
      check(currBlockId === "light" && !stagePauseTimer, "revisit same beat as original");
      toggleReadingTrack(); toggleReadingTrack();
      await loadSaveData(save);
      check(currBlockId === "bridge" && blockIdx === 4 && !stagePauseTimer,
            "load without stale hold");
      original(); loadScene("s"); stepForward(); stepForward();
      check(blockIdx===4 && byId("dialogue-text").textContent === lines[2].text+lines[3].text,
            "original opens the full source group");
      original(); stepForward();
      check(currBlockId==="spoken" && !stagePauseTimer, "one advance from summary");
      stepBackward();
      check(currBlockId==="bridge" && blockIdx===4, "one rollback to summary");
      voicedBlocks.add("s:details");
      const split = collectReadingPage(lines[2],lines,3,"s");
      check(split.next===3 && displayBlockText(split.page[0])===lines[2].text,
            "never absorb a voiced line");
      voicedBlocks.clear();
      jumpToSceneBlock("s","details");
      check(byId("dialogue-text").textContent===lines[3].text && !stagePauseTimer &&
            briefOf(lines[3]), "direct seek to the middle keeps the source and group metadata");
      const steps = [{progress:1,duration_ms:900}];
      scenes.s.blocks = [lines[0],
        {type:"command",id:"arrive",command:"show",character:"a",position:"L1",
         extensions:{"n2s.entrance":{origin:"left",steps}}}, lines[4],
        {type:"command",id:"depart",command:"hide",character:"a",
         extensions:{"n2s.exit":{destination:"left",steps}}}, lines[5]];
      loadScene("s"); stepForward();
      const arrival = createSaveData();
      check(arrival.after_command && arrival.stage_snapshot.on_stage.length===1, "in transit");
      stepBackward();
      check(currBlockId === "start" && !onStage.a && !stagePauseTimer, "return from transit");
      await loadSaveData(arrival);
      check(currBlockId==="spoken" && onStage.a && !stagePauseTimer, "arrive on load");
      stepForward();
      const exit = createSaveData();
      check(exit.after_command && exit.stage_snapshot.on_stage.length===0, "settled snapshot");
      await loadSaveData(exit);
      check(currBlockId==="edit" && !onStage.a && !stagePauseTimer, "gone on load");
      scenes.s.blocks = [lines[0], lines[1], scenes.s.blocks[1], lines[4]];
      loadScene("s"); stepForward();
      const beat = stagePauseTimer;
      check(beat && silentPage, "brief beat before transition");
      stepForward();
      const route = stagePauseTimer;
      check(route && route !== beat && !silentPage, "transition owns next timer");
      original(); original();
      check(route === stagePauseTimer && !silentPage && createSaveData().after_command,
            "compare cannot restart an earlier silent page during transit");
      stepForward();
      check(currBlockId==="spoken" && !stagePauseTimer, "settle transit once");
      const narrow = Boolean(reader && innerWidth < innerHeight && innerWidth <= 620);
      for (const [a,b] of [["L1","M"],["M","R1"]]) {
        onStage = {a:{position:a},b:{position:b},hidden:{backstage:true,position:"L3"},
                   outside:{position:"SR"}};
        const before = JSON.stringify(onStage);
        const gap = () => parseFloat(getStageLeft(onStage.b))-parseFloat(getStageLeft(onStage.a));
        check(gap()===(narrow ? 32 : 16), "adjacent portrait spacing");
        check(JSON.stringify(onStage)===before, "framing never rewrites actor positions");
        check(getStageLeft(onStage.outside)==="112%", "offstage remains outside");
        for(const position of ["SL","SR","offscreen_left","offscreen_right"]) {
          onStage.outside.position=position;
          const hidden = {type:"dialogue",speaker:"outside",expression:"happy",text:"好。"};
          check(!presentReadingLine(hidden), "no offstage focus");
          const sprite=document.querySelector('#char-layer [data-char-id="outside"]');
          check(sprite.hidden && !sprite.offsetWidth, "no offstage portrait "+position);
        }
        onStage.a.placement = {x:.40,depth:.2};
        check(getStageLeft(onStage.a)==="40%" && gap()===stageX(onStage.b)-40,
              "honour precise placement");
        onStage.a = {position:"L2"};
        onStage.b = {position:"R2"};
        check(gap()===54, "distant actors stay put");
      }
      document.body.dataset.result="ok";
    }).catch(e => document.body.dataset.result=e.stack);
    """
    source = web.load_player_html("static" if published else "preview").decode()
    hook = (
        "if (reader) init().catch(error => reader.failed(error, () => location.reload()));"
        if published
        else "    init();"
    )
    probe = "{" + f"const lines = {blocks};" + script + "}"
    page = tmp_path / "tracks.html"
    page.write_text(source.replace(hook, "if (reader) " + probe if published else probe), "utf-8")
    _check_browser(tmp_path, page.as_uri(), screen)


def test_web_word_performance_uses_independent_clock(tmp_path: Path) -> None:
    block = (Path(__file__).parent / "fixtures/word_performance.json").read_text(encoding="utf-8")
    setup = (
        _FRAME_CLOCK
        + """
    const fixture = {manifest:{entry_scene:"s", package_id:"p"}, characters:[
      {id:"char_shen",display_name:"掌柜"}, {id:"char_su",display_name:"师兄"}],
      scenes:{s:{id:"s",title:"酒钱",blocks:[
        {type:"command",command:"show",character:"char_shen",position:"L1"},
        {type:"command",command:"show",character:"char_su",position:"R1",expression:"serious"},
        sample, {type:"narration",id:"tail",text:"酒上来了。"}
      ]}}};
    window.fetch = async url => Response.json(
      url === "/api/package" ? fixture : {scene_id:"s",block_index:2});
    """
    )
    checks = """
    const check = (ok, msg) => { if (!ok) throw Error(msg); };
    const face = () => onStage.char_su.expression;
    const text = () => document.getElementById("dialogue-text").textContent;
    const next = () => document.getElementById("btn-next").click();
    advance(199);
    check(face() === "serious" && Array.from(text()).length === 8, "before the last character");
    advance(1);
    check(face() === "happy" && text() === sample.text, "trigger on second occurrence at end");
    check(document.querySelector(".act-nod")?.dataset.charId === "char_su", "listener nod");
    advance(349); check(face() === "happy", "first hold");
    advance(1); check(face() === "neutral", "silent beat after text finished");
    const save = createSaveData();
    const nativeInterval = window.setInterval;
    let autoTick;
    window.setInterval = fn => { autoTick = fn; return 9; };
    document.getElementById("btn-auto").click();
    advance(649); autoTick();
    check(currBlockId === sample.id && face() === "neutral", "auto waits");
    advance(1); check(face() === "happy" && onStage.char_su.facing === "left", "second smile");
    autoTick(); check(currBlockId === "tail" && face() === "happy", "settled next page");
    stopAutoAndSkip(); window.setInterval = nativeInterval;
    document.getElementById("btn-prev").click();
    check(currBlockId === sample.id && face() === "happy" && onStage.char_su.facing === "left",
          "rewind settles once");
    await loadSaveData(save);
    check(face() === "happy" && text() === sample.text && onStage.char_su.facing === "left",
          "restore whole page");
    jumpToSceneBlock("s", sample.id);
    next(); check(face() === "happy" && onStage.char_su.facing === "left", "instant reveal");
    next(); advance(2000);
    check(currBlockId === "tail" && onStage.char_su.facing === "left", "settle turn once");
    document.getElementById("performance-speed").value = "22.5";
    jumpToSceneBlock("s", sample.id); advance(399); check(face() === "serious", "slower text");
    advance(1); check(face() === "happy", "slower trigger");
    advance(350); check(face() === "neutral", "same first hold");
    advance(650); check(face() === "happy", "same second hold");
    jumpToSceneBlock("s", "tail");
    check(face() === "happy" && onStage.char_su.facing === "left", "seek folds timed state");
    """
    script = (
        f"const sample = {block};\n{setup}\ninit().then(async () => {{\n{checks}"
        '\ndocument.body.dataset.result="ok";}).catch(e => document.body.dataset.result=e.stack);'
    )
    page = tmp_path / "performance.html"
    page.write_text(
        web.load_player_html().decode().replace("    init();", script), encoding="utf-8"
    )
    _check_browser(tmp_path, page.as_uri())


@pytest.mark.parametrize("window_size", ["1280,800", "390,844"])
def test_web_sentence_join_obeys_queue_and_page_clock(tmp_path: Path, window_size: str) -> None:
    script = (
        _FRAME_CLOCK
        + """
    const left = {type:"narration",id:"start",text:"A🌠"};
    const commands = [
      {type:"command",id:"entry",command:"show",character:"b",position:"R1"},
      {type:"command",id:"bell",command:"sfx",asset:"ding"},
      {type:"effect",id:"fx",action:"trigger",effect:"flash"},
      {type:"command",id:"reaction",command:"act",character:"b",action:"nod",
       extensions:{"n2s.stage_pause":0.1}}
    ];
    const join = {previous:"start",after_chars:2,commands:commands.map(b=>b.id)};
    const right = {type:"narration",id:"answer",actor:"b",text:"BCD",expression:"sad",
      extensions:{"n2s.direction":{sentence_join:join,
        performances:[{actor:"b",after_text:"C",steps:[{expression:"happy"}]}]}}};
    const tail = {type:"narration",id:"tail",text:"EF",
      extensions:{"n2s.direction":{sentence_join:{previous:"answer",after_chars:3,commands:[]}}}};
    const blocks = [left,...commands,right,tail,{type:"narration",id:"next",text:"G"}];
    const fixture = {manifest:{entry_scene:"s",package_id:"p"},
      characters:[{id:"b",display_name:"Nova"}],
      scenes:{s:{id:"s",title:"Orbit",blocks}}};
    window.fetch = async url => Response.json(
      url === "/api/package" ? fixture : {scene_id:"s",block_index:0});
    const events = [];
    playSoundEffect = id => events.push(id);
    executeEffect = b => events.push(b.id);
    init().then(async () => {
      const check = (ok, msg) => { if (!ok) throw Error(msg); };
      const text = () => document.getElementById("dialogue-text").textContent;
      advance(44);
      check(text() === "A" && !onStage.b && !events.length, "no early stage or audio");
      advance(1);
      check(text() === left.text && onStage.b.expression === "neutral" && stagePauseTimer &&
        events.join() === "ding,fx", "Unicode boundary and command order");
      advance(100);
      check(text() === left.text && !document.querySelector(".reaction-shot"), "hold keeps panel");
      clearStagePause();
      advance(22);
      check(text() === left.text + "B" && onStage.b.expression === "sad", "right actor after hold");
      advance(22);
      check(text() === left.text + "BC" && onStage.b.expression === "happy", "right phrase offset");
      advance(100);
      check(text() === left.text + "BCDEF" && backlog.length === 3, "one page, original anchors");
      const save = createSaveData();
      check(save.block_id === "start" && !save.stage_snapshot.on_stage.length, "entry snapshot");
      stepForward();
      check(currBlockId === "next" && events.length === 2, "no duplicate commands");
      stepBackward();
      check(currBlockId === "start" && onStage.b.expression === "happy" && events.length === 2,
        "rewind with no duplicate impulses");
      await loadSaveData(save);
      check(onStage.b.expression === "happy" && text().endsWith("EF") && events.length === 2,
        "load settles without replaying sound or flash");
      jumpToSceneBlock("s", "start");
      advance(45);
      stepForward();
      check(!stagePauseTimer && text().endsWith("EF") && events.length === 4, "click during hold");
      toggleReadingTrack();
      check(!createSaveData().stage_snapshot.on_stage.length, "track switch keeps entry");
      jumpToSceneBlock("s", "next");
      stepBackward();
      check(currBlockId === "start", "seek then rewind to joined page");
      jumpToSceneBlock("s", "answer");
      check(currBlockId === "answer" && onStage.b.expression === "sad", "precise right anchor");
      const firstPage = () => { jumpToSceneBlock("s","start"); return currentReadingPage.length; };
      voicedBlocks.add("s:answer");
      check(firstPage() === 1, "voice");
      voicedBlocks.clear();
      const live = scenes.s.blocks;
      live[1].condition = "enabled";
      check(firstPage() === 1, "condition");
      delete live[1].condition;
      live[3].action = "start";
      check(firstPage() === 1, "persistent effect");
      live[3].action = "trigger";
      live.splice(1, 0, {...commands[1],id:"mod"});
      check(firstPage() === 1, "inserted command");
      live.splice(1,1);
      const target = live[5], meta = target.extensions["n2s.direction"].sentence_join;
      meta.after_chars = 3;
      check(firstPage() === 1, "stale offset");
      meta.after_chars = 2;
      target.type = "dialogue";
      check(firstPage() === 1, "dialogue");
      target.type = "narration";
      target.text = "W".repeat(70);
      const panel = document.getElementById("dialogue-text");
      panel.style.flex = "0 0 100px";
      check(firstPage() === 1, "narrow panel");
      panel.style.flex = "0 0 800px";
      check(firstPage() === 2, "wider panel");
      panel.style.flex = "";
      target.text = "BCD";
      check(firstPage() === 3, "restore joined text");
      const heard = events.length;
      skipTimer = 1;
      stepForward();
      check(currBlockId === "next" && onStage.b.expression === "happy" && !stagePauseTimer &&
        events.length === heard, "skip settles once without replaying audio");
      panel.style.cssText = "font:20px/30px monospace;height:96px;flex:0 0 20ch";
      live[0].text = target.text = live[6].text = "W".repeat(25);
      meta.after_chars = live[6].extensions["n2s.direction"].sentence_join.after_chars = 25;
      check(firstPage() === 2, "only first two segments fit");
      jumpToSceneBlock("s", "next");
      stepBackward();
      check(currBlockId === "tail", "reverse uses forward pagination");
      live.unshift({type:"command",id:"setup",command:"show",character:"b",position:"L1"});
      live[1].text = "AB";
      meta.after_chars = 2;
      live[1].extensions = {"n2s.direction":{performances:[{actor:"b",after_text:"B",steps:[
        {expression:"happy",hold_ms:100},{expression:"angry",hold_ms:50}
      ]}]}};
      jumpToSceneBlock("s", "start");
      advance(45);
      check(text() === "AB" && onStage.b.expression === "happy", "first hold at seam");
      advance(100);
      check(text() === "AB" && onStage.b.expression === "angry" && events.length === heard,
        "second hold at seam");
      advance(50);
      check(events.length === heard + 2 && stagePauseTimer, "run commands after final hold");
      document.body.dataset.result = "ok";
    }).catch(e => document.body.dataset.result = e.stack);
    """
    )
    page = tmp_path / "sentence-join.html"
    page.write_text(
        web.load_player_html().decode().replace("    init();", script), encoding="utf-8"
    )
    _check_browser(tmp_path, page.as_uri(), window_size)


@pytest.mark.parametrize("zipped", [False, True])
def test_web_binding_from_package_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zipped: bool
) -> None:
    pack = tmp_path / "pack"
    shutil.copytree(Path(__file__).resolve().parents[3] / "examples" / "minimal", pack)
    manifest = json.loads((pack / "manifest.json").read_bytes())
    scene_file = pack / "story/scenes/sc_0001.json"
    scene = json.loads(scene_file.read_bytes())
    ids = ["head", "spoken", "tail", "embedded", "one", "two"]
    scene["blocks"] = [
        {
            "id": block_id,
            "type": "narration",
            "text": block_id,
            "extensions": {"n2s.direction": {"join_previous": ids[i - 1]}} if i else {},
        }
        for i, block_id in enumerate(ids)
    ]
    scene_file.write_text(json.dumps(scene), encoding="utf-8")
    (pack / "clip.wav").write_bytes(b"voice")
    (pack / "voice_map.json").write_text('{"embedded":"clip.wav"}', encoding="utf-8")
    if zipped:
        pack = Path(shutil.make_archive(str(tmp_path / "archive"), "zip", pack)).rename(
            tmp_path / "packed.storypack"
        )
    recorded = recorded_voice_mod_dir(pack, manifest["package_id"])
    recorded.mkdir(parents=True)
    (recorded / "mod.json").write_text(
        json.dumps({"target_package_id": manifest["package_id"]}), encoding="utf-8"
    )
    (recorded / "clip.wav").write_bytes(b"voice")
    (recorded / "voice_map.json").write_text(
        '{"sc_0001:spoken":"clip.wav","one":"missing.wav"}', encoding="utf-8"
    )
    probe = web.load_player_html().replace(
        b"    init();",
        b"""
        init().then(() => {
          for (const expected of ["head", "spoken", "tail", "embedded", "onetwo"]) {
            const line = document.getElementById("dialogue-text").textContent;
            if (line !== expected) throw new Error("expected " + expected + ", got " + line);
            document.getElementById("btn-next").click();
          }
          document.body.dataset.result = "ok";
        }).catch(error => document.body.dataset.result = error.stack);
        """,
    )
    monkeypatch.setattr(web, "load_player_html", lambda: probe)
    server = web.create_web_player_server(pack)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        _check_browser(tmp_path, f"http://127.0.0.1:{server.server_port}/")
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_web_entrance_origins_settle_on_click(tmp_path: Path) -> None:
    script = """
    const blocks = [
      {type:'narration', id:'first', text:'门外。'},
      {type:'command', command:'show', character:'a', position:'M', facing:'left',
       extensions:{'n2s.entrance':{origin:'left',arc:true,
       steps:[{progress:1,duration_ms:500,easing:'linear'}]}}},
      {type:'narration', id:'last', text:'到了。'}
    ];
    const data = {manifest:{entry_scene:'s'}, characters:[{id:'a'}],
      scenes:{s:{id:'s',title:'',blocks}}};
    window.fetch = async () => Response.json(data);
    init().then(() => {
      const check = (ok, note) => {if(!ok) throw Error(note)};
      for (const origin of ['left','right','top','bottom']) {
        const motion = scenes.s.blocks[1].extensions['n2s.entrance'];
        motion.origin=origin;
        loadScene('s');
        stepForward();
        const el=document.querySelector('[data-char-id="a"]');
        const xy=el.style.translate.split(' ').map(parseFloat);
        const axis=['left','right'].includes(origin)?0:1;
        const sign=['left','top'].includes(origin)?-1:1;
        check(stagePauseTimer!==null && sign*xy[axis]>30, origin);
        stepForward();
        check(!el.style.translate && stagePauseTimer===null, 'settle '+origin);
        check(currentReadingPage[0].id==='last', 'continue '+origin);
      }
      // Sample the actual rendered position without relying on browser frame timing.
      Object.defineProperty(performance, 'now', {value:()=>0, configurable:true});
      let frame;
      window.requestAnimationFrame = cb => {frame=cb; return 1};
      for (const edge of ['left','right','top','bottom']) {
        const route = {destination:edge,arc:edge==='left',steps:[
          {progress:.5,duration_ms:400}, {progress:.5,duration_ms:200},
          {progress:1,duration_ms:400}]};
        scenes.s.blocks = [blocks[0],blocks[1],blocks[2],
          {type:'command',command:'hide',character:'a',extensions:{'n2s.exit':route}},
          {type:'narration',id:'gone',text:'走远了。'}];
        loadScene('s'); stepForward(); stepForward(); stepForward();
        const el=document.querySelector('[data-char-id="a"]'), draw=frame;
        draw(410);
        const xy=el.style.translate.split(' ').map(parseFloat);
        const axis=['left','right'].includes(edge)?0:1;
        check((['left','top'].includes(edge)?-1:1)*xy[axis]>30,'exit moves '+edge);
        if(route.arc) check(xy[1]<0,'exit arc rises');
        const mid=el.style.translate;
        draw(590); check(el.style.translate===mid,'exit holds');
        stepForward();
        check(!onStage.a && !document.querySelector('[data-char-id="a"]') &&
          currentReadingPage[0].id==='gone' && !stagePauseTimer,'skip exit '+edge);
      }
      scenes.s.blocks = blocks;
      const sample = (steps, times) => {
        scenes.s.blocks[1].extensions['n2s.entrance'] = {origin:'right',steps};
        loadScene('s'); stepForward();
        const draw=frame, el=document.querySelector('[data-char-id="a"]');
        const start=parseFloat(el.style.translate);
        const positions=times.map(ms=>{
          draw(ms);
          return 1-parseFloat(el.style.translate)/start;
        });
        stepForward();
        return positions;
      };
      for (const [arrival, speed] of [[undefined, 0.45652], ['pass', 0.45652],
                                      ['slow', 0.1875], ['stop', 0]]) {
        const [a,b,c]=sample([{progress:.7,duration_ms:1200,arrival},
                              {progress:1,duration_ms:800}], [1198,1200,1202]);
        check(Math.abs(b-.7)<.0001, 'reach waypoint');
        check(Math.abs((b-a)*500-speed)<.007 && Math.abs((c-b)*500-speed)<.007,
              'join speed ' + arrival);
      }
      const [near,at,during,end,after]=sample([
        {progress:.5,duration_ms:1200,arrival:'pass'}, {progress:.5,duration_ms:800},
        {progress:1,duration_ms:1000}], [1198,1200,1600,2000,2020]);
      check(Math.abs(near-at)<.00002 && at===during && during===end && after>end,
            'hold the waypoint for 800 ms, then move again');
      for (const [easing, middle] of [['ease_in', .4375], ['linear', .5], ['ease_out', .5625]]) {
        const [before,join,after,mid]=sample([
          {progress:1/3,duration_ms:600}, {progress:2/3,duration_ms:600,easing},
          {progress:1,duration_ms:600}], [598,600,602,900]);
        check(Math.abs((join-before)*500-5/9)<.009 && Math.abs((after-join)*500-5/9)<.009,
              'easing preserves join speed '+easing);
        check(Math.abs(mid-(1+middle)/3)<.0001, 'easing shapes the interior '+easing);
      }
      const protection = document.getElementById('chk-reduce-effects');
      const gentle = [{progress:.45,duration_ms:360}, {progress:.45,duration_ms:180},
                      {progress:1,duration_ms:220}];
      const before = sample(gentle, [180,380,500,620]);
      protection.click();
      const soft = sample(gentle, [180,380,500,620]);
      check(before.every((x,i)=>x===soft[i]) && soft[1]===soft[2], 'same travel and pause');
      const actor = document.querySelector('[data-char-id="a"]');
      renderStage('a', 'a', 'tremble', 'a', 'strong');
      check(getComputedStyle(actor).animationName === 'none', 'gentle micro-gesture');
      protection.click();
      check(getComputedStyle(actor).animationName === 'act-tremble', 'explicit gesture');
      presentReadingLine({type:'dialogue',speaker:'a',expression:'angry',text:'好。'});
      check(getComputedStyle(actor).animationName === 'none', 'expression alone never shakes');
      const enter = (id,position,ms) => ({type:'command',command:'show',character:id,
        position, facing:'right', extensions:{'n2s.anonymous':true,
          'n2s.entrance':{origin:'left',steps:[{progress:1,duration_ms:ms}]}}});
      const leave = id => ({type:'command',command:'hide',character:id,extensions:{
        'n2s.exit':{destination:'right',steps:[{progress:1,duration_ms:400}]}}});
      const pair = [blocks[0], enter('a','L1',400), enter('b','R1',800), blocks[2],
        leave('a'),leave('b'),{type:'narration',id:'end',text:'散场。'}];
      scenes.s.blocks = pair;
      loadScene('s'); stepForward();
      const left=document.querySelector('[data-char-id="a"]');
      const right=document.querySelector('[data-char-id="b"]');
      check(onStage.a.anonymous && onStage.b.anonymous && !left.hidden && !right.hidden,
            'both unnamed actors move');
      check(stagePauseEnd===800 && left.style.translate===right.style.translate,
            'longest clock and spacing');
      frame(450);
      check(!left.style.translate && parseFloat(right.style.translate)<0, 'finish independently');
      stepForward();
      check(currBlockId==='last' && !right.style.translate, 'skip whole group');
      stepForward(); frame(200);
      check(parseFloat(left.style.translate)>0 && left.style.translate===right.style.translate,
            'departure holds spacing');
      stepForward();
      check(currBlockId==='end' && !onStage.a && !onStage.b,'departure settled');
      pair[2].condition='not_selected';
      loadScene('s'); stepForward();
      check(stagePauseEnd===400 && !onStage.b, 'conditional actor never pulled in');
      stepForward();
      check(currBlockId==='last' && !onStage.b, 'condition stays in normal flow');
      delete pair[2].condition;
      pair[2].extensions['n2s.stage_pause']=1.2;
      loadScene('s'); stepForward();
      check(!onStage.b && stagePauseEnd===400, 'explicit pause separates arrivals');
      stepForward();
      check(onStage.b && stagePauseEnd===1200, 'respect pause longer than motion');
      stepForward();
      document.body.dataset.result='ok';
    }).catch(e=>document.body.dataset.result=e.stack);
    """
    file = tmp_path / "entrance.html"
    file.write_bytes(web.load_player_html().replace(b"    init();", script.encode()))
    _check_browser(tmp_path, file.as_uri())


def test_publish_web_story_and_assets(tmp_path: Path) -> None:
    archive = pack_storypack(Path("examples/ferry-lantern"), tmp_path / "game.storypack")
    original = archive.read_bytes()
    output = web.export_static_player(archive, tmp_path)
    assert archive.read_bytes() == original
    index = json.loads((output / "package.json").read_bytes())
    scenes = index["scenes"]
    entry = index["manifest"]["entry_scene"]
    assert scenes[entry]["blocks"]
    assert any("chunk" in row for row in scenes.values())
    full = json.loads(web._serialize_pkg(web.load_package(archive)))
    portraits = [a for a in index["assets"] if a["kind"] == "portrait"]
    assert portraits
    original_requests = {a["id"]: a["request"] for a in full["assets"]}
    for portrait in portraits:
        assert portrait["request"] == {
            key: original_requests[portrait["id"]][key]
            for key in ("character", "expression", "variant")
        }
    for sid, row in scenes.items():
        if sid != entry:
            assert "blocks" not in row
            assert json.loads((output / row["chunk"]).read_bytes())[sid] == full["scenes"][sid]
    images = [a for a in index["assets"] if a["file"].endswith(".webp")]
    assert images
    for image in images:
        data = (output / image["file"]).read_bytes()
        assert data[8:12] == b"WEBP"
        assert hashlib.sha256(data).hexdigest() == image["sha256"]
    assert not (output / "provenance").exists()
    assert web._web_image(b"invalid" * 12000) is None


def test_published_player_resume_and_modes(tmp_path: Path) -> None:
    script = """
    const check = (condition, msg) => { if (!condition) throw Error(msg); };
    const click = id => document.getElementById(id).click();
    const key = code => window.dispatchEvent(new KeyboardEvent("keydown", {code, cancelable:true}));
    const line = id => ({id, type:"narration", text:id});
    const fixture = {manifest:{title:"Test",package_id:"p",entry_scene:"a"}, scenes:{
      a:{id:"a", title:"Title",blocks:[
        {id:"stage", type:"command", command:"background",asset:"backdrop"},
        {id:"unfinished",type:"command",command:"background",asset:"draft",extensions:{"n2s.event_cg":true}},
        {id:"item",type:"command",command:"item_popup",asset:"lamp"},
        {id:"missing",type:"command",command:"item_popup",asset:"pending"},
        {id:"sun",type:"effect",action:"start",effect:"sunbeams"},
        {id:"amb",type:"command",command:"ambient",asset:"tone"},
        line("first"), {id:"stop",type:"command",command:"ambient",action:"stop"},
        {id:"branch",type:"choice",options:[{
          id:"yes",text:"yes",set:{"affinity+":1},to:"b",blocks:[line("inside")]
        }]}]},
      b:{id:"b",chunk:"./story/0.json"}
    },assets:[{kind:"portrait",id:"unused",file:"assets/unused.png"},
      {kind:"ambient",id:"tone",file:"assets/tone.ogg"},
      {kind:"background",id:"backdrop",resolver:"placeholder",file:"assets/bg.png"},
      {kind:"cg",id:"draft",resolver:"placeholder",file:"assets/draft.png"},
      {kind:"item",id:"pending",resolver:"placeholder",file:"assets/pending.png"},
      {kind:"item",id:"lamp",file:"assets/lamp.png"},
      {kind:"cg",id:"future",file:"assets/later.png"}]};
    const requests = [];
    window.fetch = async url => {
      requests.push(url);
      if (url === "./package.json") return Response.json(fixture);
      if (url === "./story/0.json") return Response.json({b:{id:"b",blocks:[line("next")]}});
      throw Error(url);
    };
    localStorage.clear();
    document.getElementById("performance-speed").value="0";
    init().then(async () => {
      check(!document.getElementById("scene-select") && reader.muted, "player only");
      check(!preloadedImages.size && requests.length===1, "no eager fetch");
      check(activeItemPopup && readSlot("auto").block_id==="first", "first save");
      check(readSlot("album").join()==="lamp","unseen art stays locked");
      const first = readSlot("auto");
      check(currentBg==="backdrop" && !eventCgActive &&
        activeItemPopup.asset==="lamp","pending illustrations");
      const old = structuredClone(first);
      check(first.stage_snapshot.ambient==="tone", "snapshot includes explicit ambience");
      delete old.stage_snapshot.ambient;
      Object.assign(old.stage_snapshot, {background:"draft",event_cg:true,item:{asset:"pending"}});
      await loadSaveData(old);
      check(currentAmbient==="tone", "restore legacy audio only before the anchor");
      check(currentBg==="backdrop" && !eventCgActive && !activeItemPopup, "legacy pending art");
      executeStageCommand({command:"background",asset:"future",extensions:{"n2s.event_cg":true}},true);
      check(eventCgActive && currentBg==="future","real illustration");
      await loadSaveData(first);
      key("KeyH"); stepForward();
      check(reader.paused && currBlockId==="first","privacy pause");
      key("KeyH");
      key("KeyM"); check(!reader.muted, "unmute");
      click("btn-next");
      check(activeChoiceBlock && readSlot("auto").block_id==="branch", "choice checkpoint");
      check(!activeItemPopup && !currentAmbient, "item and audio are gone after their page");
      selectChoiceOption(0);
      const save = readSlot("auto");
      check(save.inline_resume.choice_id==="branch" && save.block_id==="inside", "inline");
      await loadSaveData(first);
      check(activeItemPopup?.asset==="lamp" && persistentEffects.sunbeams,"restore stage");
      jumpToSceneBlock("a", "first");
      check(activeItemPopup?.asset==="lamp" && !eventCgActive, "jump restores reached art");
      currScene.blocks.splice(4, 0, {id:"pause", type:"command", command:"wait", duration:2});
      loadScene("a");
      check(stagePauseTimer && activeItemPopup, "item is staged before a pause");
      stepForward();
      check(activeItemPopup && currBlockId==="first", "a pause is not a page turn");
      currScene.blocks.splice(4, 1);
      await loadSaveData(save);
      check(currBlockId==="inside" && variables.affinity===1, "no double increment");
      check(!currentAmbient, "a saved silent page stays silent");
      document.querySelector('[data-view="text"]').click();
      check(document.querySelector("#paper").textContent.includes("inside"), "text");
      document.querySelector('[data-view="lite"]').click();
      check(reduceEffects && currBlockId==="inside","lite");
      stepForward();
      await new Promise(resolve => setTimeout(resolve, 75));
      check(currScene.id==="b" && currBlockId==="next" && variables.affinity===1, "next scene");
      check(requests.length===2 && readSlot("auto").scene_id==="b", "chunk fetched once");
      currentAmbient = "tone";
      jumpToSceneBlock("b", "next");
      check(!currentAmbient, "seek cannot carry ambience from a different scene");
      check(!await loadSaveData({...save,block_id:"removed"}), "stale inline");
      check(!await loadSaveData({...save,package_id:"other"}), "wrong package");
      check(currScene.id==="b" && currBlockId==="next","bad save must not move the player");
      stageFx.play({effect:"sunbeams",action:"start"});
      stageFx.play({effect:"rain",action:"start"});
      stageFx.play({effect:"downpour",action:"start"});
      check(!persistentEffects.rain && persistentEffects.downpour, "precipitation is exclusive");
      stageFx.play({effect:"downpour",action:"stop"});
      check(!persistentEffects.downpour && persistentEffects.sunbeams,"stop one layer");
      check(stageFx.resolve("heartbeat")==="heartbeat" &&
        stageFx.resolve("magic_circle")==="magic_circle" &&
        stageFx.resolve("pressure")==="pressure" && !stageFx.resolve("missing"),"effects");
      for (const id of CATALOG_IDS) check(stageFx.resolve(id),id);
      document.body.dataset.result = "ok";
    }).catch(error => document.body.dataset.result=error.stack);
    """
    ids = list(json.loads((web.default_vocab_dir() / "effects.json").read_bytes())["effects"])
    html_source = web.load_player_html("static").decode()
    page = tmp_path / "published.html"
    page.write_text(
        html_source.replace(
            "if (reader) init().catch(error => reader.failed(error, () => location.reload()));",
            "if (reader) {" + script.replace("CATALOG_IDS", json.dumps(ids)) + "}",
        ),
        encoding="utf-8",
    )
    _check_browser(tmp_path, page.as_uri(), "390,844")


def _check_browser(tmp_path: Path, url: str, window_size: str | None = None) -> None:
    browser = next(
        (
            path
            for name in (
                "chromium",
                "google-chrome",
                "chrome",
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            )
            if (path := shutil.which(name))
        ),
        None,
    )
    if browser is None:
        pytest.skip("Chromium browser unavailable")
    run = subprocess.run(
        [
            browser,
            "--headless",
            *([f"--window-size={window_size}"] if window_size else []),
            "--no-sandbox",
            "--disable-gpu",
            "--disable-background-networking",
            "--no-first-run",
            f"--user-data-dir={tmp_path / 'profile'}",
            "--virtual-time-budget=1500",
            "--dump-dom",
            url,
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=True,
    )
    result = re.search(r'<body[^>]* data-result="([^"]*)"', run.stdout)
    assert result, run.stderr[-1500:]
    assert html.unescape(result[1]) == "ok"
