(() => {
  const model = window.HubJackpotModel;
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const wrap = (value, length) => ((value % length) + length) % length;
  const symbols = ['seven', 'bar', 'cherry', 'bell', 'melon', 'star'];
  const guaranteeWindow = 10;
  const reelDurations = [1310, 1690, 2090];
  const reducedReelDurations = [410, 530, 650];
  const jackpotAccelerationTime = 2000;
  const play = { round: 0, jackpotRound: 1 + Math.floor(Math.random() * guaranteeWindow), reels: model?.initial };

  function spinOutcome(round, jackpotRound, random = Math.random) {
    const pick = options => options[Math.floor(random() * options.length)];
    const odds = round > guaranteeWindow ? 0.014 : 0;
    const chance = random();
    if (round === jackpotRound || chance < odds) return ['seven', 'seven', 'seven'];
    if (chance < odds + 0.10) return Array(3).fill(pick(symbols.filter(symbol => symbol !== 'seven')));
    const first = pick(symbols);
    const second = pick(symbols.filter(symbol => symbol !== first));
    if (chance < odds + 0.41) {
      const pair = [first, first, first];
      pair[Math.floor(random() * 3)] = second;
      return pair;
    }
    return [first, second, pick(symbols.filter(symbol => symbol !== first && symbol !== second))];
  }

  function prizeFor(outcome) {
    if (outcome.every(symbol => symbol === 'seven')) return 'jackpot';
    const distinct = new Set(outcome).size;
    return distinct === 1 ? 'triple' : distinct === 2 ? 'pair' : '';
  }

  function downwardStop(from, index, length, turns) {
    return from - length * turns - wrap(from - index, length);
  }

  function reelMotion(from, strip, symbol, index, jackpot, reduced, random = Math.random) {
    const durations = reduced ? reducedReelDurations : reelDurations;
    const acceleration = jackpot && index === 2;
    const stops = strip.flatMap((value, position) => value === symbol ? [position] : []);
    const stop = stops[Math.floor(random() * stops.length)];
    const turns = acceleration ? (reduced ? 2 : 5) : (reduced ? 1 : 2 + index);
    const to = downwardStop(from, stop, strip.length, turns);
    const boost = acceleration ? {
      after: durations[1],
      position: from - (reduced ? 0.75 : 2.25) * strip.length,
      entrySpeed: reduced ? -0.0025 : -0.0065,
    } : null;
    return { from, to, duration: boost ? boost.after + jackpotAccelerationTime : durations[index], boost };
  }

  function reelPosition(reel, elapsed) {
    const { from, to, duration, boost } = reel;
    if (elapsed >= duration) return to;
    if (!boost) {
      const p = elapsed / duration;
      const eased = 1 - (1 - p) ** 3 - 3 * p * (1 - p) ** 8;
      return from + (to - from) * eased;
    }
    if (elapsed < boost.after) {
      const p = elapsed / boost.after;
      const easing = p ** 2 * (3 - 2 * p);
      const entry = boost.entrySpeed * boost.after * p ** 2 * (p - 1);
      return from + (boost.position - from) * easing + entry;
    }
    const p = (elapsed - boost.after) / jackpotAccelerationTime;
    const entryTravel = boost.entrySpeed * jackpotAccelerationTime;
    return boost.position + entryTravel * p + (to - boost.position - entryTravel) * p ** 2;
  }

  function jackpotMotion(reel, elapsed, reduced) {
    if (reduced || !reel.boost || elapsed <= reel.boost.after || elapsed >= reel.duration) return null;
    const progress = (elapsed - reel.boost.after) / jackpotAccelerationTime;
    const amplitude = 0.13 * progress ** 1.25;
    const phase = (9 * progress + 6 * progress ** 2) * Math.PI * 2;
    return {
      x: amplitude * Math.sin(phase), y: amplitude * 0.62 * Math.sin(phase * 0.8),
      trail: Math.max(0, (progress - 0.46) / 0.54) ** 1.15,
    };
  }

  function createSlotAudio() {
    let context;
    function tone(frequency, delay, duration, volume, wave, attack = 0.012) {
      if (context?.state !== 'running') return;
      const start = context.currentTime + delay;
      const oscillator = context.createOscillator();
      const envelope = context.createGain();
      oscillator.type = wave;
      oscillator.frequency.setValueAtTime(frequency, start);
      envelope.gain.setValueAtTime(0.001, start);
      envelope.gain.exponentialRampToValueAtTime(volume, start + attack);
      envelope.gain.exponentialRampToValueAtTime(0.001, start + duration);
      oscillator.connect(envelope).connect(context.destination);
      oscillator.onended = () => {
        oscillator.disconnect();
        envelope.disconnect();
      };
      oscillator.start(start);
      oscillator.stop(start + duration + 0.012);
    }
    return {
      unlock() {
        const Audio = window.AudioContext || window.webkitAudioContext;
        if (!Audio) return;
        try {
          context ??= new Audio();
          if (context.state === 'suspended' || context.state === 'interrupted') context.resume().catch(() => {});
        } catch { /* Playback depends on browser support and user interaction. */ }
      },
      land(index) {
        tone(173 + index * 48, 0, 0.11, 0.075, 'triangle');
      },
      gear(progress) {
        tone(305 + 125 * progress, 0, 0.035, 0.025 + 0.017 * progress, 'square', 0.002);
      },
      win(prize) {
        const jackpot = prize === 'jackpot';
        const notes = jackpot ? [523.25, 659.25, 783.99, 1046.5, 1318.5] : [523.25, 659.25, 783.99];
        if (jackpot) {
          tone(82, 0, 0.13, 0.14, 'triangle', 0.003);
          tone(565, 0, 0.042, 0.056, 'square', 0.002);
        }
        notes.forEach((note, index) => tone(note, (index + Number(jackpot)) * 0.095, 0.28, 0.072, 'triangle'));
      },
      dispose() {
        if (context && context.state !== 'closed') context.close().catch(() => {});
      },
    };
  }

  let coinFrames;
  function coinSprites() {
    if (coinFrames) return coinFrames;
    coinFrames = Array.from({ length: 25 }, (_, index) => {
      const sprite = document.createElement('canvas');
      sprite.width = sprite.height = 56;
      const ctx = sprite.getContext('2d');
      const turn = index / 24 * Math.PI;
      const center = 28;
      const radius = 20;
      const faceWidth = Math.max(0.45, Math.abs(Math.cos(turn)) * radius);
      const halfDepth = Math.sin(turn) * 6;
      const left = center - halfDepth;
      const right = center + halfDepth;
      const edge = ctx.createLinearGradient(0, 8, 0, 48);
      for (const [at, color] of [[0, '#ffe18a'], [0.26, '#ffb631'], [0.51, '#c77a28'], [0.81, '#e99d35'], [1, '#ae5b25']]) {
        edge.addColorStop(at, color);
      }
      ctx.fillStyle = edge;
      ctx.strokeStyle = '#ba762c91';
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.moveTo(left, center - radius);
      ctx.lineTo(right, center - radius);
      ctx.ellipse(right, center, faceWidth, radius, 0, -Math.PI / 2, Math.PI / 2);
      ctx.lineTo(left, center + radius);
      ctx.ellipse(left, center, faceWidth, radius, 0, Math.PI / 2, Math.PI * 1.5);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      const front = turn <= Math.PI / 2 ? right : left;
      const side = front === right ? -1 : 1;
      for (let step = -4; step <= 4; step++) {
        const angle = step * 0.29;
        const x = side * faceWidth * Math.cos(angle);
        const y = center + radius * Math.sin(angle);
        ctx.beginPath();
        ctx.moveTo(left + x, y);
        ctx.lineTo(right + x, y);
        ctx.strokeStyle = step % 2 ? '#fff0b185' : '#a4673273';
        ctx.stroke();
      }
      ctx.translate(front, center);
      ctx.scale(faceWidth / radius, 1);
      const face = ctx.createLinearGradient(-radius, -radius, radius, radius);
      for (const [at, color] of [[0, '#fff1b2'], [0.3, '#ffda67'], [0.63, '#ffb631'], [1, '#e58222']]) face.addColorStop(at, color);
      ctx.fillStyle = face;
      ctx.strokeStyle = '#c48739a8';
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.arc(0, 0, radius, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.strokeStyle = '#fff0b3';
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(0, 0, radius - 2.1, 0, Math.PI * 2);
      ctx.stroke();
      ctx.strokeStyle = '#bb803d9e';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(0, 0, radius - 4.2, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      for (let point = 0; point < 10; point++) {
        const angle = point * Math.PI / 5 - Math.PI / 2;
        const reach = point % 2 === 0 ? 11.3 : 5.2;
        ctx.lineTo(reach * Math.cos(angle), reach * Math.sin(angle));
      }
      ctx.closePath();
      ctx.strokeStyle = '#b678349e';
      ctx.lineWidth = 0.8;
      ctx.fillStyle = '#ffe18a';
      ctx.fill();
      ctx.stroke();
      return sprite;
    });
    return coinFrames;
  }

  function createCelebration(canvas, host) {
    const ctx = canvas.getContext('2d');
    const colors = ['#ed524f', '#ffc346', '#238fce', '#67bb8a', '#b479da', '#ff8fae'];
    let width = 0;
    let height = 0;
    let burst;
    const between = (min, max) => min + Math.random() * (max - min);
    function resize(bounds) {
      const ratio = Math.min(devicePixelRatio, 1.75);
      width = bounds.width;
      height = bounds.height;
      const bitmapWidth = Math.round(width * ratio);
      const bitmapHeight = Math.round(height * ratio);
      if (canvas.width !== bitmapWidth) canvas.width = bitmapWidth;
      if (canvas.height !== bitmapHeight) canvas.height = bitmapHeight;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    }
    function clear() {
      if (burst) ctx.clearRect(0, 0, width, height);
      burst = null;
    }
    function start(prize, now) {
      if (!ctx || !prize) return;
      const coins = prize === 'jackpot';
      const count = coins ? 120 : prize === 'triple' ? 62 : 34;
      const sizeScale = host.clientWidth * 1.16 < 320 ? 0.76 : 1;
      burst = {
        time: now, coins, frames: coins ? coinSprites() : null, duration: coins ? 2.28 : 1.8,
        particles: Array.from({ length: count }, (_, index) => ({
          x: between(0.36, 0.64), y: between(0.52, 0.73),
          vx: between(-0.36, 0.36), vy: between(-1.48, -0.59),
          phase: between(0, Math.PI * 2), twist: between(-8, 8),
          size: between(coins ? 4.4 : 2.3, coins ? 10.6 : 5.8) * sizeScale,
          delay: between(0, coins ? 0.32 : 0.14), color: colors[index % colors.length],
        })),
      };
    }
    function draw(now) {
      if (!burst) return false;
      const { time, coins, frames, duration, particles } = burst;
      const elapsed = (now - time) / 1000;
      if (elapsed >= duration) { clear(); return false; }
      const effectBounds = canvas.getBoundingClientRect();
      const machineBounds = host.getBoundingClientRect();
      const burstWidth = machineBounds.width * 1.16;
      const burstHeight = machineBounds.height * 1.45;
      const originX = machineBounds.left - effectBounds.left - (burstWidth - machineBounds.width) / 2;
      const originY = machineBounds.top - effectBounds.top - machineBounds.height * 0.19;
      resize(effectBounds);
      ctx.clearRect(0, 0, width, height);
      for (const piece of particles) {
        const t = elapsed - piece.delay;
        if (t < 0) continue;
        const x = originX + burstWidth * (piece.x + piece.vx * t * (1 - 0.17 * t));
        const y = originY + burstHeight * (piece.y + piece.vy * t + 0.82 * t ** 2);
        const wobble = Math.cos(piece.phase + t * 9);
        ctx.save();
        ctx.globalAlpha = clamp((duration - elapsed) * 2.2, 0, 1);
        ctx.translate(x, y);
        ctx.rotate(piece.phase + piece.twist * t);
        if (coins) {
          const turn = wrap(piece.phase + t * 9, Math.PI);
          const frame = frames[Math.round(turn / Math.PI * (frames.length - 1))];
          const diameter = piece.size * 3.25;
          ctx.drawImage(frame, -diameter / 2, -diameter / 2, diameter, diameter);
        } else {
          ctx.fillStyle = piece.color;
          ctx.fillRect(-piece.size / 2, -piece.size, piece.size * (0.35 + 0.65 * Math.abs(wobble)), piece.size * 2);
        }
        ctx.restore();
      }
      return true;
    }
    return { clear, start, draw };
  }

  function paintFallbackReel(canvas, strip, position) {
    const key = position.toFixed(3);
    if (canvas.dataset.position === key) return;
    canvas.dataset.position = key;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const { width, height } = canvas;
    const center = Math.floor(position);
    const rowHeight = height / 3;
    ctx.clearRect(0, 0, width, height);
    for (let row = center - 1; row <= center + 2; row++) {
      const symbol = strip[wrap(row, strip.length)];
      const top = height / 2 + (row - position - .5) * rowHeight;
      model.drawSymbol(ctx, symbol, 4, top - 1, width - 8, rowHeight + 2);
    }
  }

  function createView(host) {
    const renderer = new model.Renderer({ alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 1.75));
    renderer.setClearColor(0, 0);
    renderer.toneMapping = model.toneMapping;
    renderer.toneMappingExposure = 1.03;
    renderer.domElement.setAttribute('aria-hidden', 'true');
    const scene = new model.Scene();
    const camera = new model.OrthographicCamera(-4, 4, 4, -4, 0.1, 100);
    const pmrem = new model.PMREMGenerator(renderer);
    const room = new model.RoomEnvironment();
    const reflections = pmrem.fromScene(room, 0.043);
    scene.environment = reflections.texture;
    scene.environmentIntensity = 0.73;
    room.dispose();
    pmrem.dispose();
    scene.add(new model.HemisphereLight('#fff1df', '#684052', 0.89));
    for (const [color, strength, x, y, z] of [
      ['#fff0d7', 2.4, -5, 9, 8], ['#fcb7ae', 0.77, 5, 5, 2], ['#e7bbff', 1.53, 0, 5, -6],
    ]) {
      const light = new model.DirectionalLight(color, strength);
      light.position.set(x, y, z);
      scene.add(light);
    }
    const cabinet = new model.Group();
    scene.add(cabinet);
    const trail = { value: 0 };
    const { arm, maps, lights } = model.createCabinet(cabinet, trail);
    const target = new model.Vector3(model.centerX, model.centerY, model.centerZ);
    const ray = new model.Raycaster();
    const point = new model.Vector2();
    host.append(renderer.domElement);
    return {
      canvas: renderer.domElement,
      resize() {
        const width = host.clientWidth;
        const height = host.clientHeight;
        if (!width || !height) return;
        const aspect = width / height;
        const viewHeight = Math.max(6.10, 9.25 / aspect);
        renderer.setSize(width, height, false);
        camera.top = viewHeight / 2;
        camera.bottom = -camera.top;
        camera.right = camera.top * aspect;
        camera.left = -camera.right;
        camera.updateProjectionMatrix();
      },
      render({ yaw, pitch, reels, pull, spinning, celebrating, shakeX, shakeY, reelTrail, now }) {
        const distance = Math.cos(pitch) * 20;
        camera.position.set(Math.sin(yaw) * distance, Math.sin(pitch) * 20, Math.cos(yaw) * distance).add(target);
        camera.lookAt(target);
        const cabinetDepth = 3.96 * Math.abs(Math.sin(yaw)) + 1.66 * Math.abs(Math.cos(yaw));
        const limit = target.y * Math.cos(pitch) + cabinetDepth * Math.abs(Math.sin(pitch));
        const zoom = Math.min(1, camera.top / (limit + 0.2));
        if (camera.zoom !== zoom) {
          camera.zoom = zoom;
          camera.updateProjectionMatrix();
        }
        arm.rotation.x = pull * 0.96;
        cabinet.position.set(shakeX, shakeY, 0);
        trail.value = reelTrail * 0.36 / model.strips.at(-1).length;
        maps.forEach((map, index) => {
          const length = model.strips[index].length;
          map.offset.y = -wrap(reels[index], length) / length;
        });
        lights.forEach((material, index) => {
          const pulse = Math.sin(now * 0.015 - index * 1.25) ** 2;
          material.emissiveIntensity = celebrating ? 0.60 + 0.95 * pulse : spinning ? 0.20 + 0.30 * pulse : 0.10;
        });
        renderer.render(scene, camera);
      },
      hit(clientX, clientY) {
        const rect = host.getBoundingClientRect();
        point.set((clientX - rect.left) / rect.width * 2 - 1, 1 - (clientY - rect.top) / rect.height * 2);
        ray.setFromCamera(point, camera);
        return ray.intersectObject(cabinet, true).some(({ object }) => !object.material.transparent);
      },
      dispose() {
        const geometries = new Set();
        const materials = new Set();
        cabinet.traverse(object => {
          if (!object.isMesh) return;
          geometries.add(object.geometry);
          for (const material of [object.material].flat()) materials.add(material);
        });
        for (const geometry of geometries) geometry.dispose();
        const textures = new Set([...materials].map(material => material.map).filter(Boolean));
        for (const texture of textures) texture.dispose();
        for (const material of materials) material.dispose();
        reflections.dispose();
        renderer.dispose();
        renderer.domElement.remove();
      },
    };
  }

  const initialFrame = () => ({ yaw: 0.28, pitch: 0.16, reels: [...model.initial], pull: 0,
    spinning: false, celebrating: false, shakeX: 0, shakeY: 0, reelTrail: 0, now: 0 });

  function attachPreview(host) {
    const frame = initialFrame();
    let view;
    try { view = createView(host); } catch { return; }
    const redraw = () => {
      view.resize();
      view.render(frame);
      host.dataset.renderer = 'webgl';
    };
    const observer = new ResizeObserver(redraw);
    observer.observe(host);
    redraw();
    return () => { observer.disconnect(); view.dispose(); };
  }

  function attachMachine(host, effectCanvas) {
    play.round = 0;
    play.jackpotRound = 1 + Math.floor(Math.random() * guaranteeWindow);
    play.reels = model.initial;
    const fallback = host.querySelector('.slot-fallback');
    const fallbackReels = [...fallback.querySelectorAll('canvas')];
    const effects = createCelebration(effectCanvas, host);
    const audio = createSlotAudio();
    let view;
    try { view = createView(host); } catch { /* WebGL is optional for a local preview. */ }
    let showPoster = !view;
    const controller = new AbortController();
    const { signal } = controller;
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
    const frame = initialFrame();
    let yaw = frame.yaw;
    let pitch = frame.pitch;
    let hoverYaw = 0;
    let hoverPitch = 0;
    let pointer;
    let animation;
    let raf = 0;
    let lastFrame = 0;
    let celebrationsEnd = 0;
    const requestFrame = () => { if (!raf && !document.hidden) raf = requestAnimationFrame(draw); };
    const syncRender = () => {
      view?.resize();
      requestFrame();
    };
    const observer = new ResizeObserver(syncRender);
    observer.observe(host);
    function draw(now) {
      raf = 0;
      const step = 1 - Math.exp(-Math.min(now - lastFrame, 60) / 68);
      lastFrame = now;
      frame.now = now;
      const nextYaw = yaw + hoverYaw;
      const nextPitch = pitch + hoverPitch;
      frame.yaw += (nextYaw - frame.yaw) * step;
      frame.pitch += (nextPitch - frame.pitch) * step;
      const moving = Math.abs(nextYaw - frame.yaw) + Math.abs(nextPitch - frame.pitch) > 0.001;
      frame.spinning = Boolean(animation);
      frame.shakeX = frame.shakeY = frame.reelTrail = 0;
      if (animation) {
        const elapsed = Math.max(0, now - animation.started);
        const lastReel = animation.reels.at(-1);
        frame.pull = Math.sin(Math.PI * Math.min(1, elapsed / (reducedMotion.matches ? 230 : 570))) ** 1.42;
        const motion = jackpotMotion(lastReel, elapsed, reducedMotion.matches);
        if (motion) {
          frame.shakeX = motion.x;
          frame.shakeY = motion.y;
          frame.reelTrail = motion.trail;
        }
        animation.reels.forEach((reel, index) => {
          frame.reels[index] = reelPosition(reel, elapsed);
          if (reel.boost || reel.landed || elapsed < reel.duration) return;
          reel.landed = true;
          audio.land(index);
        });
        if (elapsed >= lastReel.duration) {
          play.round++;
          play.reels = frame.reels.map((value, index) => wrap(value, model.strips[index].length));
          frame.reels = [...play.reels];
          host.setAttribute('aria-busy', 'false');
          host.dataset.lastPrize = animation.prize;
          if (animation.prize) audio.win(animation.prize);
          if (!reducedMotion.matches && animation.prize) {
            celebrationsEnd = now + (animation.prize === 'jackpot' ? 1050 : 400);
            effects.start(animation.prize, now);
          }
          animation = null;
        } else if (lastReel.boost && elapsed >= lastReel.boost.after) {
          const tooth = Math.floor((lastReel.boost.position - frame.reels.at(-1)) / 2);
          if (tooth > animation.gearTooth) {
            animation.gearTooth = tooth;
            audio.gear((elapsed - lastReel.boost.after) / jackpotAccelerationTime);
          }
        }
      }
      const wasCelebrating = frame.celebrating;
      frame.celebrating = now < celebrationsEnd;
      if (view) view.render(frame);
      else if (!showPoster) {
        const degrees = Math.atan(Math.sin(frame.yaw) * 0.65) * 180 / Math.PI;
        fallback.style.transform = `translate(${frame.shakeX * 28}px, ${-frame.shakeY * 28}px) perspective(420px) rotateY(${-degrees}deg) rotateX(${-frame.pitch * 25}deg)`;
        fallback.style.setProperty('--lever-pull', `${frame.pull * 26}deg`);
        fallbackReels.forEach((canvas, index) => paintFallbackReel(canvas, model.strips[index], frame.reels[index]));
      }
      const renderer = view ? 'webgl' : 'canvas';
      if (!showPoster && host.dataset.renderer !== renderer) {
        fallback.hidden = Boolean(view);
        host.dataset.renderer = renderer;
      }
      const particles = effects.draw(now);
      if (animation || frame.spinning || frame.celebrating || wasCelebrating || moving || particles) requestFrame();
    }
    function spin() {
      if (animation) return;
      showPoster = false;
      audio.unlock();
      const fast = reducedMotion.matches;
      const outcome = spinOutcome(play.round + 1, play.jackpotRound);
      const prize = prizeFor(outcome);
      effects.clear();
      celebrationsEnd = 0;
      host.setAttribute('aria-busy', 'true');
      animation = { started: performance.now(), prize, gearTooth: -1, reels: frame.reels.map((from, index) =>
        reelMotion(from, model.strips[index], outcome[index], index, prize === 'jackpot', fast)) };
      requestFrame();
    }
    function release(event) {
      if (pointer?.id !== event.pointerId) return false;
      const click = !pointer.dragged;
      pointer = undefined;
      host.classList.remove('is-dragging');
      return click;
    }
    host.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0) return;
      pointer = { id: event.pointerId, x: event.clientX, y: event.clientY, dragged: false };
      host.setPointerCapture(event.pointerId);
    }, { signal });
    host.addEventListener('pointermove', event => {
      if (pointer?.id !== event.pointerId) return;
      const dx = event.clientX - pointer.x;
      const dy = event.clientY - pointer.y;
      if (!pointer.dragged && Math.hypot(dx, dy) < 5) return;
      showPoster = false;
      pointer = { id: pointer.id, x: event.clientX, y: event.clientY, dragged: true };
      host.classList.add('is-dragging');
      yaw -= dx * 0.014;
      pitch = clamp(pitch + dy * 0.009, -0.22, 0.85);
      requestFrame();
    }, { signal });
    host.addEventListener('pointerup', event => {
      if (release(event) && (!view || view.hit(event.clientX, event.clientY))) spin();
    }, { signal });
    for (const eventName of ['pointercancel', 'lostpointercapture']) host.addEventListener(eventName, release, { signal });
    host.addEventListener('click', event => { if (event.detail === 0) spin(); }, { signal });
    host.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      showPoster = false;
      yaw += event.key === 'ArrowLeft' ? 0.15 : event.key === 'ArrowRight' ? -0.15 : 0;
      pitch = clamp(pitch + (event.key === 'ArrowUp' ? 0.12 : event.key === 'ArrowDown' ? -0.12 : 0), -0.22, 0.85);
      requestFrame();
    }, { signal });
    window.addEventListener('pointermove', event => {
      if (event.pointerType !== 'mouse' || pointer || reducedMotion.matches || !host.dataset.renderer) return;
      const { clientWidth, clientHeight } = document.documentElement;
      // The camera orbits opposite the direction the cabinet appears to turn.
      hoverYaw = clamp(event.clientX / clientWidth - 0.5, -0.5, 0.5) * -0.21;
      hoverPitch = clamp(event.clientY / clientHeight - 0.5, -0.5, 0.5) * 0.12;
      requestFrame();
    }, { capture: true, passive: true, signal });
    const centerHover = () => { hoverYaw = hoverPitch = 0; requestFrame(); };
    document.documentElement.addEventListener('pointerleave', centerHover, { signal });
    window.addEventListener('blur', centerHover, { signal });
    reducedMotion.addEventListener('change', () => {
      if (!reducedMotion.matches) return;
      celebrationsEnd = 0;
      effects.clear();
      centerHover();
    }, { signal });
    view?.canvas.addEventListener('webglcontextlost', event => {
      event.preventDefault();
      view?.dispose();
      view = null;
      syncRender();
    }, { signal });
    document.addEventListener('visibilitychange', requestFrame, { signal });
    syncRender();
    return () => {
      controller.abort();
      observer.disconnect();
      cancelAnimationFrame(raf);
      view?.dispose();
      audio.dispose();
    };
  }

  window.HubSlotMachine = { attachMachine, attachPreview };
})();
