// Shared by the embedded preview and the static edition. No frames are scheduled when idle.
function createStageFx(catalog) {
  const canvas = document.getElementById("weather-canvas");
  const ctx = canvas.getContext("2d");
  const stage = document.getElementById("stage");
  const weather = new Set(["rain","downpour","snow","bamboo_leaves","sakura","fireflies",
    "embers","sandstorm","fog_veil","autumn","sunbeams","bubbles","dandelion","meteor","aurora"]);
  const native = new Set([...weather, "camera_push","screen_shake","lightning","flash",
    "heartbeat","pressure","memory","gloom","defocus","blackout","letterbox","speed_zoom",
    "soft_light","comic","glitch","scan","bokeh","teardrop","shock","notification","envelope",
    "confusion","anger","realization","silence","dust_puff","magic_circle","character_hit",
    "impact_slash","clash","cross_cut","sword_wave","palm","twinkle","hearts","camera_flash"]);
  const tau = Math.PI * 2;
  const gold = "#ffdf91", white = "#fffdf2", ice = "#abedff", rose = "#ff8b98";
  const particles = Array.from({length: 96}, () => ({
    x: Math.random(), y: Math.random(), r: .35 + Math.random() * .65, a: Math.random() * tau
  }));
  const starts = new Map();
  let shots = [], frame = 0, last = -Infinity, w = 0, h = 0, unit = 1;
  const gentle = () => reduceEffects || reducedMotion.matches;
  const clamp = (n, a, b) => Math.max(a, Math.min(n, b));

  function resolve(id) {
    const seen = new Set();
    while (Object.hasOwn(catalog, id) && !seen.has(id)) {
      if (native.has(id)) return id;
      seen.add(id);
      id = catalog[id].fallback;
    }
    return null;
  }

  function number(id, key, raw, fallback) {
    const spec = catalog[id]?.params[key];
    const value = Number.isFinite(raw) ? raw : (spec?.default ?? fallback);
    return clamp(value, spec?.min ?? 0, spec?.max ?? 1);
  }

  function play(block) {
    const id = resolve(block.effect);
    if (!id) return;
    if (block.action === "stop") {
      delete persistentEffects[id];
      starts.delete(id);
      shots = shots.filter(s => s.id !== id);
      sync();
      return;
    }
    const params = block.params || {};
    const start = storyTime();
    if (weather.has(id)) {
      if (["rain","snow","downpour"].includes(id)) {
        for (const key of ["rain","snow","downpour"]) {
          delete persistentEffects[key];
          starts.delete(key);
        }
      }
      persistentEffects[id] = params;
      starts.set(id, start);
    } else if (!skipTimer && reader?.mode !== "text") {
      const strength = number(id, "intensity", params.intensity, .82);
      const duration = 1000 * number(id, "duration", params.duration, .9);
      const shot = {id, params, strength, duration, start};
      if (id === "camera_push") {
        const zoom = number(id, "zoom", params.zoom, 1.08);
        shot.zoom = gentle() ? 1 : 1 + (zoom - 1) * strength;
        stage.style.transform = "scale(" + shot.zoom + ")";
      }
      shots = shots.filter(s => s.id !== id);
      shots.push(shot);
      if (shots.length > 6) shots.shift();
    }
    sync();
  }

  function reset() {
    shots = [];
    starts.clear();
    stage.style.filter = "";
    stage.style.transform = "scale(1)";
    for (const key of Object.keys(persistentEffects)) starts.set(key, storyTime());
    sync();
  }

  function sync() {
    cancelAnimationFrame(frame);
    frame = 0;
    last = -Infinity;
    if (document.hidden || reader?.paused) return;
    if (reader?.mode === "text" || (!shots.length && !Object.keys(persistentEffects).length)) {
      if (w) ctx.clearRect(0, 0, w, h);
      stage.classList.remove("shaking");
      stage.style.transform = "scale(1)";
      stage.style.filter = "";
      return;
    }
    frame = requestAnimationFrame(draw);
  }

  function line(x1,y1,x2,y2,color,width) {
    ctx.beginPath();
    ctx.moveTo(x1,y1);
    ctx.lineTo(x2,y2);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
  }
  function circle(x,y,r,color,width = 0) {
    ctx.beginPath();
    ctx.arc(x,y,r,0,tau);
    if (width) { ctx.strokeStyle = color; ctx.lineWidth = width; ctx.stroke(); }
    else { ctx.fillStyle = color; ctx.fill(); }
  }
  function glow(x,y,r,color) {
    const light = ctx.createRadialGradient(x,y,0,x,y,r);
    light.addColorStop(0, color);
    light.addColorStop(1, color + "00");
    ctx.fillStyle = light;
    ctx.fillRect(x-r,y-r,r*2,r*2);
  }
  function star(x,y,r,color) {
    glow(x,y,1.4*r,color);
    line(x-r,y,x+r,y,white,1.5);
    line(x,y-r*1.5,x,y+r*1.5,white,2);
  }
  function ambient(id, t, power) {
    const alpha = ctx.globalAlpha;
    const count = Math.round((gentle() ? 22 : 46 + power*48) * (id === "downpour" ? 1 : .8));
    if (id === "fog_veil" || id === "aurora") {
      const fog = id === "fog_veil";
      ctx.globalAlpha *= fog ? .17 : .35;
      for (let i=0; i<6; i++) {
        const x = w * (i*.22 + .13*Math.sin(t*.2+i));
        const y = h * ((fog ? .61 : .13) + .1*Math.cos(t*.33+i*2));
        glow(x,y,.65*h, fog ? "#dae5ed" : i%2 ? "#7fffe0" : "#9d94ff");
      }
      return;
    }
    if (id === "sunbeams") {
      ctx.save();
      ctx.transform(1,0,-.38,1,0,0);
      for (let i=0; i<4; i++) {
        const x = w * (.26+i*.13+.025*Math.sin(t*.6+i));
        const ray = ctx.createLinearGradient(x,0,x+w*.12,0);
        ray.addColorStop(0,"#ffe8ae00");
        ray.addColorStop(.5,"#fff2b967");
        ray.addColorStop(1,"#ffe8ae00");
        ctx.fillStyle = ray;
        ctx.fillRect(x,0,w*.12,h);
      }
      ctx.restore();
    }
    for (let i=0; i<count; i++) {
      const p = particles[i], r = p.r * unit;
      let x = p.x*w + Math.sin(t*.75+p.a)*14*r;
      let y = ((p.y+t*.11*p.r)%1)*h;
      ctx.globalAlpha = alpha*(.5+.45*Math.sin(t*1.6+p.a));
      if (id === "rain" || id === "downpour") {
        const heavy = id === "downpour";
        y = ((p.y+t*p.r*(heavy ? 2.2 : 1.4))%1)*h;
        x = p.x*w-y*.16;
        if (x < 0) x += w;
        line(x, y, x-3*r, y+18*r, "#c7e2ff", heavy ? 1.7 : 1);
        if (heavy && y > h*.91) {
          ctx.beginPath();
          ctx.ellipse(x,h*(.64+.29*p.x),13*r,3*r,0,0,tau);
          ctx.strokeStyle = ice;
          ctx.stroke();
        }
      } else if (id === "sandstorm" || id === "meteor") {
        x = ((p.x+t*.6*p.r)%1)*w;
        if (id === "meteor") {
          if (i > 9) break;
          const u = (p.y+t*.58)%1;
          line((p.x*1.3-u*.5)*w,u*h,(p.x*1.3-u*.5)*w+56*r,u*h-58*r,ice,1.8*r);
        } else line(x,y,x+20*r,y+3*r,"#eac192",2);
      } else if (["autumn","sakura","bamboo_leaves"].includes(id)) {
        ctx.fillStyle = {sakura:"#ffcbdf",autumn:"#f79a54",bamboo_leaves:"#a8d78a"}[id];
        ctx.beginPath();
        ctx.ellipse(x,y,7*r,(id==="bamboo_leaves"?1.6:3.8)*r,t+p.a,0,tau);
        ctx.fill();
      } else if (id === "bubbles") circle(x,h-y,6*r,ice,1);
      else if (id === "fireflies" || id === "embers") {
        const color = id === "fireflies" ? "#e0ff89" : "#ff9c56";
        glow(x,h-y,11*r,color);
        circle(x,h-y,2*r,white);
      } else {
        circle(x,y,(id==="snow"?3:2)*r,white);
        if (id === "dandelion") line(x,y,x+4*r,y+8*r,white,1);
      }
    }
  }

  function origin(id, p) {
    if (Number.isFinite(p.x) && Number.isFinite(p.y)) return [w*clamp(p.x,0,1),h*clamp(p.y,0,1)];
    const el = p.target && document.querySelector('#char-layer [data-char-id="' + CSS.escape(p.target) + '"]:not([hidden])');
    const feet = catalog[id]?.anchor === "feet";
    if (!el) return [w*.5, h*(feet ? .72 : .39)];
    const box = el.getBoundingClientRect(), scene = stage.getBoundingClientRect();
    return [(box.x+box.width*.5-scene.x)*w/scene.width,
      (box.y+box.height*(feet ? .93 : .37)-scene.y)*h/scene.height];
  }

  function sign(id,x,y,u) {
    const drop = id === "teardrop";
    ctx.translate(x, y + (drop ? 1 : -1)*u*48*unit);
    ctx.scale(unit, unit);
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.shadowColor = "#17213288";
    ctx.shadowBlur = 8;
    if (id === "notification" || id === "envelope") {
      ctx.rotate(-.1+.12*u);
      ctx.fillStyle = "#fff4d8";
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(-39,-25,78,50,7);
      else ctx.rect(-39,-25,78,50);
      ctx.fill();
      ctx.shadowBlur = 0;
      if (id === "envelope") {
        for (const side of [-1,1]) {
          line(36*side,-21,0,4,"#93634b",2);
          line(36*side,20,10*side,-1,"#b68668",2);
        }
        circle(0,4,7,"#bd5548");
      } else {
        for (let i=-1;i<=1;i++) circle(i*17, -4*Math.sin(u*tau+i),4,"#3a515e");
        circle(35,-21,11,"#df5968");
        circle(35,-21,4,white);
      }
    } else if (drop || id === "hearts") {
      ctx.fillStyle = drop ? ice : rose;
      ctx.beginPath();
      if (drop) {
        ctx.moveTo(0,-28);
        ctx.bezierCurveTo(-52,38,52,38,0,-28);
      } else {
        ctx.moveTo(0,24);
        ctx.bezierCurveTo(-60,-18,-13,-36,0,-13);
        ctx.bezierCurveTo(13,-36,60,-18,0,24);
      }
      ctx.fill();
      circle(-7,drop?3:-16,3,white);
    } else if (id === "anger") {
      for (let i=0;i<4;i++) {
        ctx.rotate(tau/4);
        ctx.beginPath(); ctx.moveTo(5,28); ctx.quadraticCurveTo(3,3,28,5);
        ctx.strokeStyle = "#ff735d"; ctx.lineWidth = 5; ctx.stroke();
      }
    } else if (id === "confusion") {
      ctx.beginPath();
      for (let i=0;i<85;i++) ctx.lineTo(i*.36*Math.cos(i*.24+u*5),i*.27*Math.sin(i*.24+u*5));
      ctx.strokeStyle = gold; ctx.lineWidth = 4; ctx.stroke();
    }
  }

  function burst(id, p, u) {
    const [x,y] = origin(id,p);
    const size = Math.min(w,h), r = size*(.08+.23*u);
    const rect = color => {ctx.fillStyle=color; ctx.fillRect(0,0,w,h);};
    if (id === "flash" || id === "camera_flash" || id === "lightning") {
      ctx.globalAlpha *= gentle() ? .12 : id === "lightning" ? .48+.41*Math.cos(u*tau*2) : .7;
      rect(p.color || white);
      if (id === "lightning" && !gentle()) {
        for (let i=0; i<9; i++) line(w*(.6+Math.sin(i*7.9)*.055),h*i/11,
          w*(.6+Math.sin((i+1)*7.9)*.055),h*(i+1)/11,white,3);
      }
    } else if (["heartbeat","pressure","gloom"].includes(id)) {
      const beat = id === "heartbeat";
      const pulse = .42 + (beat ? .13*Math.sin(u*tau*2) : 0);
      const grad = ctx.createRadialGradient(w/2,h/2,size*.14,w/2,h/2,Math.hypot(w,h)*pulse);
      grad.addColorStop(0,"#100f2000");
      grad.addColorStop(1,beat?"#93082fb8":"#050716e0");
      rect(grad);
    } else if (id === "blackout") rect("#000");
    else if (id === "letterbox") {
      ctx.fillStyle="#000";
      ctx.fillRect(0,0,w,h*.1); ctx.fillRect(0,h*.9,w,h*.1);
    } else if (id === "comic") {
      const gap = Math.max(8,w/115);
      for (let i=0;i<w;i+=gap) for (let j=0;j<h;j+=gap) {
        const d = Math.hypot(i/w-.5,j/h-.43);
        if (d>.28) circle(i,j,gap*(d-.27),"#ffc2df");
      }
    } else if (id === "soft_light" || id === "bokeh" || id === "twinkle") {
      for (const a of particles.slice(0,16)) {
        ctx.globalAlpha *= .98;
        if (id === "twinkle") star(a.x*w,a.y*h,16*a.r,gold);
        else glow(a.x*w,(a.y-u*.14)*h,size*a.r*(id==="bokeh" ? .09 : .28),a.x>.5?gold:rose);
      }
    } else if (id === "scan" || id === "glitch") {
      if (id === "scan") {
        line(0,h*u,w,h*u,ice,3);
        rect("#3eb9e521");
      } else for (let i=0;i<14;i++) {
        const a = particles[i];
        ctx.fillStyle = i%2 ? "#86fcff7c" : "#fb348e62";
        ctx.fillRect(a.x*w*.7,(a.y+u*.12)%1*h,w*.25,4*a.r);
      }
    } else if (id === "shock" || id === "speed_zoom") {
      for (let i=0;i<54;i++) {
        const a = tau*i/54, q = size*(.13+.32*particles[i].r+u*.08);
        line(x+q*Math.cos(a),y+q*Math.sin(a),x+w*Math.cos(a),y+h*Math.sin(a),white,2*particles[i].r);
      }
    } else if (id === "magic_circle" || id === "palm") {
      ctx.translate(x,y);
      if (id === "magic_circle") ctx.scale(1,.36);
      ctx.rotate(u*2);
      circle(0,0,r,gold,3); circle(0,0,r*.86,white,1.5);
      for (let i=0;i<8;i++) {
        line(0,-r,r*.707,r*.707,gold,1.8);
        ctx.rotate(tau/8);
      }
    } else if (id === "dust_puff" || id === "character_hit" || id === "clash") {
      const dust = id === "dust_puff";
      for (const a of particles.slice(0,26)) {
        const dx = Math.cos(a.a)*r*a.r, dy = Math.sin(a.a)*r*a.r;
        if (dust) glow(x+dx,y-Math.abs(dy)*.4,36*a.r,"#efd6b7");
        else line(x+dx*.58,y+dy*.58,x+dx,y+dy,gold,3*a.r);
      }
      if (!dust) star(x,y,34*unit,white);
    } else if (["impact_slash","sword_wave","cross_cut"].includes(id)) {
      ctx.translate(x,y);
      ctx.lineCap = "round";
      ctx.shadowColor = ice; ctx.shadowBlur = 12;
      for (let i=0;i<(id==="cross_cut"?2:1);i++) {
        ctx.rotate(i?1.4:-.7);
        ctx.beginPath();
        ctx.arc(0,size*.37,size*.45,-2.46,-2.46+Math.min(1,u*2.8)*1.8);
        ctx.strokeStyle = white;
        ctx.lineWidth = 5*unit;
        ctx.stroke();
      }
    } else if (id === "realization") star(x,y-size*.13,54*unit,gold);
    else if (id === "silence") {
      for (let i=0; i<3; i++) if (u>i*.18) circle(x+(i-1)*19,y,6,white);
    } else sign(id,x,y,u);
  }

  function draw(time) {
    frame = 0;
    if (reader?.paused || document.hidden) return;
    const now = storyTime(time);
    if (now-last < (gentle() ? 65 : 30)) {
      frame = requestAnimationFrame(draw);
      return;
    }
    last = now;
    w = stage.clientWidth; h = stage.clientHeight;
    if (!w || !h) return;
    unit = clamp(Math.min(w,h) / 540, .7, 1.6);
    const scale = Math.min(devicePixelRatio || 1,1.5,Math.sqrt(1800000/(w*h)));
    const width = Math.round(w*scale), height = Math.round(h*scale);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width; canvas.height = height;
    }
    ctx.setTransform(width/w,0,0,height/h,0,0);
    ctx.clearRect(0,0,w,h);
    const soft = gentle();
    for (const [id, p] of Object.entries(persistentEffects)) {
      if (!weather.has(id)) continue;
      const elapsed = (now-(starts.get(id) ?? 0))/1000;
      if (Number.isFinite(p.duration) && elapsed >= number(id,"duration",p.duration,60)) {
        delete persistentEffects[id]; starts.delete(id); continue;
      }
      const strength = number(id,"intensity",p.intensity,.7);
      ctx.save();
      ctx.globalAlpha = strength*(soft ? .35 : 1);
      ambient(id, reducedMotion.matches ? 0 : elapsed, strength);
      ctx.restore();
    }
    shots = shots.filter(s => now-s.start < s.duration);
    let zoom = 1, x = 0, y = 0, filter = "";
    for (const {id,params,start,strength,duration,zoom:peak} of shots) {
      const u = clamp((now-start)/duration,0,1);
      const amount = Math.sin(Math.PI*u)*strength;
      if (id === "camera_push") zoom = soft ? 1 : peak;
      else if (id === "screen_shake") {
        const amp = soft ? 0 : clamp(Number(params.amplitude)||8,2,24)*amount;
        x = Math.sin(u*26)*amp; y = Math.cos(u*19)*amp*.54;
      } else if (id === "defocus") filter = "blur(" + amount*(soft?1:5) + "px)";
      else if (id === "memory") filter = "sepia(" + amount + ")";
      else {
        ctx.save();
        ctx.globalAlpha = amount*(soft ? .35 : 1);
        burst(id,params,u);
        ctx.restore();
      }
    }
    stage.classList.toggle("shaking", !!(x || y));
    stage.style.filter = filter;
    stage.style.transform = (x || y) ? "scale("+zoom+") translate("+x+"px,"+y+"px)" : "scale("+zoom+")";
    if (shots.length || Object.keys(persistentEffects).length) frame = requestAnimationFrame(draw);
  }

  document.addEventListener("visibilitychange", sync);
  return {play, reset, sync, resolve};
}
