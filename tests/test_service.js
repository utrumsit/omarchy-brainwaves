#!/usr/bin/env node
"use strict";
// Mocked Service.qml tests. The actual functions and handlers are extracted
// from Service.qml (not reimplemented) and executed against a mocked QML
// environment: a mock Process (the generator player), mock Timers, and a
// mock shell/Beats bridge. Covers the crash-respawn backoff: delays, the
// retry cap, counter resets, cancellation on stop/mute or when the last
// sound is turned off, and timer expiry.

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SRC = fs.readFileSync(path.join(__dirname, "..", "Service.qml"), "utf8");
const BEATS_SRC = fs.readFileSync(path.join(__dirname, "..", "Beats.js"), "utf8");

let pass = 0, fail = 0;
function ok(name, cond) {
  if (cond) { pass++; console.log("PASS " + name); }
  else { fail++; console.log("FAIL " + name); }
}

// --- QML source extraction -------------------------------------------------

// Return the index just past the `}` matching the `{` at openIdx, skipping
// strings, escapes and // and /* */ comments.
function matchBrace(src, openIdx) {
  let depth = 0;
  let i = openIdx;
  let inStr = null;
  let inLine = false;
  let inBlock = false;
  while (i < src.length) {
    const c = src[i];
    const n = src[i + 1];
    if (inLine) {
      if (c === "\n") inLine = false;
    } else if (inBlock) {
      if (c === "*" && n === "/") { inBlock = false; i++; }
    } else if (inStr) {
      if (c === "\\") i++;
      else if (c === inStr) inStr = null;
    } else {
      if (c === "/" && n === "/") { inLine = true; i++; }
      else if (c === "/" && n === "*") { inBlock = true; i++; }
      else if (c === "\"" || c === "'") inStr = c;
      else if (c === "{") depth++;
      else if (c === "}") {
        depth--;
        if (depth === 0) return i + 1;
      }
    }
    i++;
  }
  throw new Error("unbalanced braces from index " + openIdx);
}

// All Item-level functions: `  function name(args) { ... }`.
function extractFunctions(src) {
  const fns = {};
  const re = /^  function (\w+)\(([^)]*)\)\s*\{/gm;
  let m;
  while ((m = re.exec(src))) {
    const openIdx = m.index + m[0].length - 1;
    const end = matchBrace(src, openIdx);
    fns[m[1]] = src.slice(m.index, end);
    re.lastIndex = end;
  }
  return fns;
}

// The Process block's onStarted and onExited handler bodies.
function extractProcessHandlers(src) {
  const m = /^  Process \{/m.exec(src);
  if (!m) throw new Error("Process block not found");
  const openIdx = m.index + m[0].length - 1;
  const end = matchBrace(src, openIdx);
  const block = src.slice(openIdx, end);

  const started = /onStarted:\s*\{/.exec(block);
  let onStartedSrc = null;
  if (started) {
    const o = started.index + started[0].length - 1;
    const e = matchBrace(block, o);
    onStartedSrc = block.slice(o + 1, e - 1);
  }
  const exited = /onExited:\s*function\s*\(([^)]*)\)\s*\{/.exec(block);
  let onExitedSrc = null;
  let onExitedArgs = "";
  if (exited) {
    onExitedArgs = exited[1];
    const o = exited.index + exited[0].length - 1;
    const e = matchBrace(block, o);
    onExitedSrc = block.slice(o + 1, e - 1);
  }
  return { onStartedSrc, onExitedSrc, onExitedArgs };
}

// Every Timer block: id, interval, repeat, and the onTriggered source.
function extractTimers(src) {
  const timers = {};
  const re = /^  Timer \{/gm;
  let m;
  while ((m = re.exec(src))) {
    const openIdx = m.index + m[0].length - 1;
    const end = matchBrace(src, openIdx);
    const block = src.slice(openIdx, end);
    re.lastIndex = end;
    const idM = /id:\s*(\w+)/.exec(block);
    if (!idM) continue;
    const intM = /interval:\s*(\d+)/.exec(block);
    let triggerSrc = null;
    const trigLine = /onTriggered:\s*([^\n{][^\n]*)/.exec(block);
    const trigBlock = /onTriggered:\s*\{/.exec(block);
    if (trigLine) triggerSrc = trigLine[1].trim().replace(/;\s*$/, "");
    else if (trigBlock) {
      const o = trigBlock.index + trigBlock[0].length - 1;
      const e = matchBrace(block, o);
      triggerSrc = block.slice(o + 1, e - 1);
    }
    timers[idM[1]] = {
      interval: intM ? Number(intM[1]) : null,
      repeat: /repeat:\s*true/.test(block),
      triggerSrc,
    };
  }
  return timers;
}

// Literal-valued property declarations (`property int generatorRetries: 0`),
// used so the harness starts from the QML's own defaults.
function extractLiteralProperties(src) {
  const props = {};
  const re = /^\s*(?:readonly\s+)?property\s+(?:var|bool|int|real|string|double)\s+(\w+):\s*(true|false|null|-?\d+(?:\.\d+)?|"(?:[^"\\]|\\.)*")\s*$/gm;
  let m;
  while ((m = re.exec(src))) {
    const raw = m[2];
    let val;
    if (raw === "true") val = true;
    else if (raw === "false") val = false;
    else if (raw === "null") val = null;
    else if (raw.charAt(0) === "\"") val = JSON.parse(raw);
    else val = Number(raw);
    props[m[1]] = val;
  }
  return props;
}
// --- Mocked QML environment -------------------------------------------------

function loadService() {
  // The real Beats.js, in its own sandbox (same loader as test_beats.js,
  // including the QML pragma/import line stripping).
  const beatsSrc = BEATS_SRC
    .split("\n")
    .filter((l) => !l.trim().startsWith(".pragma") && !l.trim().startsWith(".import"))
    .join("\n");
  const beats = { console };
  vm.createContext(beats);
  vm.runInContext(beatsSrc, beats, { filename: "Beats.js" });

  const warnings = [];
  const errors = [];
  const qtCallLater = [];
  const playerWrites = [];
  let playerRunning = false;

  const ctx = {
    console: {
      warn: (m) => warnings.push(String(m)),
      error: (m) => errors.push(String(m)),
      log: () => {},
    },
    Beats: beats,
    Qt: { callLater: (fn) => qtCallLater.push(fn) },
    qtCallLater,
  };
  vm.createContext(ctx);

  // QML's own literal property defaults first...
  Object.assign(ctx, extractLiteralProperties(SRC));
  // ...then the non-literal ones and the mocks.
  ctx.root = ctx;
  ctx.hydrated = true; // Component.onCompleted already ran hydrate()
  ctx.carrierHz = beats.DEFAULT_CARRIER;
  ctx.noiseColor = beats.DEFAULT_NOISE_COLOR;
  ctx.maskFreq = beats.DEFAULT_MASK_FREQ;
  ctx.entry = null;
  ctx.config = beats.config(null);
  ctx.presets = beats.PRESETS;
  ctx.pluginId = "utrumsit.brainwaves";
  ctx.sourceDir = "/mock";
  ctx.generatorPath = "/mock/binaural";
  ctx.rainFile = "/mock/assets/light-rain.mp3";
  ctx.shell = {
    shellConfig: null,
    updateEntryInline: (id, entry) => { ctx.savedEntry = entry; },
  };

  // Derived bindings the functions rely on (recomputed on access).
  const define = (name, fn) =>
    Object.defineProperty(ctx, name, { get: fn, configurable: true });
  define("preset", () => beats.resolvePreset(ctx.presetId));
  define("presetName", () => (ctx.preset ? ctx.preset.name : "Brainwaves"));
  define("effect", () => (ctx.preset ? ctx.preset.effect : ""));
  define("beatHz", () => (ctx.preset ? ctx.preset.beat : 10));
  define("presetVoice", () => beats.presetKind(ctx.preset));
  define("sounding", () => !!(ctx.playing || ctx.noiseLive || ctx.rainLive));

  // The real Process handlers from Service.qml.
  const proc = extractProcessHandlers(SRC);
  if (!proc.onStartedSrc || !proc.onExitedSrc)
    throw new Error("Process onStarted/onExited handlers not found");
  ctx.__onPlayerStarted = vm.runInContext(
    "(function () { " + proc.onStartedSrc + "\n})", ctx);
  ctx.__onPlayerExited = vm.runInContext(
    "(function (" + proc.onExitedArgs + ") { " + proc.onExitedSrc + "\n})", ctx);

  // Mock Process: setting running=true fires the real onStarted handler,
  // like Quickshell does when the generator starts.
  const player = {
    stdinEnabled: true,
    command: null,
    write(line) { playerWrites.push(line); },
    get running() { return playerRunning; },
    set running(v) {
      const next = !!v;
      if (next === playerRunning) return;
      playerRunning = next;
      if (next) ctx.__onPlayerStarted();
    },
  };
  ctx.player = player;

  // Mock Timers from the real Timer blocks. trigger() mirrors Qt: a
  // non-repeating Timer clears running before emitting triggered.
  const timers = {};
  for (const [id, def] of Object.entries(extractTimers(SRC))) {
    const t = {
      id,
      interval: def.interval,
      repeat: def.repeat,
      running: false,
      restarts: 0,
      triggerSrc: def.triggerSrc,
      start() { this.running = true; },
      stop() { this.running = false; },
      restart() { this.restarts++; this.stop(); this.start(); },
      trigger() {
        if (!this.running) return;
        if (!this.repeat) this.running = false;
        if (def.triggerSrc)
          vm.runInContext("(function () { " + def.triggerSrc + "\n})", ctx)();
      },
    };
    ctx[id] = t;
    timers[id] = t;
  }
  for (const name of ["retryTimer", "stabilityTimer", "persistTimer"])
    if (!timers[name]) throw new Error("timer not found in Service.qml: " + name);

  // The real functions from Service.qml.
  for (const text of Object.values(extractFunctions(SRC)))
    vm.runInContext(text, ctx, { filename: "Service.qml" });

  return {
    ctx, beats, timers, playerWrites, warnings, errors, qtCallLater,
    get player() { return player; },
    // Simulate the generator process exiting (crash, timer expiry, ...).
    playerExit(code) {
      playerRunning = false;
      ctx.__onPlayerExited(code);
    },
  };
}

// --- Tests -------------------------------------------------------------------

// Extraction sanity: the harness runs the real Service.qml code.
{
  const fns = extractFunctions(SRC);
  ok("service functions extracted from QML",
     Object.keys(fns).length >= 30 && typeof fns.ensureGenerator === "string"
     && typeof fns.scheduleGeneratorRetry === "string"
     && typeof fns.giveUpOnGenerator === "string");
  const proc = extractProcessHandlers(SRC);
  ok("onExited no longer respawns via Qt.callLater",
     proc.onExitedSrc.indexOf("Qt.callLater") < 0);
  const env = loadService();
  ok("retry cap is 4 in QML", env.ctx.maxGeneratorRetries === 4);
  ok("backoff base interval is 500ms in QML", env.timers.retryTimer.interval === 500);
  ok("stability window is 5-10s in QML",
     env.timers.stabilityTimer.interval >= 5000
     && env.timers.stabilityTimer.interval <= 10000);
}

// Backoff delays: 500, 1000, 2000, 4000 ms across consecutive failures.
{
  const env = loadService();
  const { ctx, timers, playerWrites, qtCallLater } = env;
  ctx.playing = true;
  env.playerExit(1);
  ok("crash schedules a retry timer (not Qt.callLater)",
     timers.retryTimer.running === true && qtCallLater.length === 0);
  ok("first retry delay is 500ms", timers.retryTimer.interval === 500);
  ok("failure streak is 1", ctx.generatorRetries === 1);
  playerWrites.length = 0;
  timers.retryTimer.trigger();
  ok("retry restarts the generator", env.player.running === true);
  ok("restart replays tone state", playerWrites.indexOf("TONES on\n") >= 0);
  env.playerExit(1);
  ok("second retry delay is 1000ms", timers.retryTimer.interval === 1000);
  ok("failure streak is 2", ctx.generatorRetries === 2);
  timers.retryTimer.trigger();
  env.playerExit(1);
  ok("third retry delay is 2000ms", timers.retryTimer.interval === 2000);
  timers.retryTimer.trigger();
  env.playerExit(1);
  ok("fourth retry delay is 4000ms", timers.retryTimer.interval === 4000);
  ok("failure streak is 4", ctx.generatorRetries === 4);
}

// Retry cap: past 4 retries the service stops respawning, clears the audio
// state cleanly, and logs.
{
  const env = loadService();
  const { ctx, timers, warnings } = env;
  ctx.playing = true;
  ctx.noiseLive = true;
  ctx.rainLive = true;
  ctx.timerArmed = true;
  ctx.timerMinutes = 30;
  ctx.muted = true;
  ctx.snapPlaying = true;
  ctx.snapNoise = true;
  ctx.snapRain = true;
  for (let i = 0; i < 4; i++) {
    env.playerExit(1);
    timers.retryTimer.trigger();
  }
  // Fifth consecutive failure: the cap is reached.
  env.playerExit(1);
  ok("retry cap stops respawning",
     timers.retryTimer.running === false && env.player.running === false);
  ok("give-up clears playing state",
     ctx.playing === false && ctx.noiseLive === false && ctx.rainLive === false);
  ok("give-up clears timer state",
     ctx.timerArmed === false && ctx.timerMinutes === 0);
  ok("give-up clears mute snapshots",
     ctx.muted === false && ctx.snapPlaying === false
     && ctx.snapNoise === false && ctx.snapRain === false);
  ok("give-up resets the streak", ctx.generatorRetries === 0);
  ok("give-up logs a warning", warnings.some((w) => /gave up/i.test(w)));
  timers.retryTimer.trigger();
  ok("no respawn after give-up", env.player.running === false);
}

// The consecutive-failure counter resets once the generator stays alive
// cleanly (stability timer), and the next crash gets the full budget.
{
  const env = loadService();
  const { ctx, timers } = env;
  ctx.playing = true;
  env.playerExit(1);
  ok("streak is 1 after crash", ctx.generatorRetries === 1);
  timers.retryTimer.trigger();
  ok("stability timer runs while alive", timers.stabilityTimer.running === true);
  timers.stabilityTimer.trigger();
  ok("healthy run resets the streak", ctx.generatorRetries === 0);
  env.playerExit(1);
  ok("backoff restarts at 500ms after reset", timers.retryTimer.interval === 500);
  ok("streak is 1 again", ctx.generatorRetries === 1);
}

// An explicit user action cancels a pending retry, resets the streak, and
// starts the generator immediately.
{
  const env = loadService();
  const { ctx, timers } = env;
  ctx.playing = true;
  env.playerExit(1);
  ok("retry pending before user action", timers.retryTimer.running === true);
  ctx.play("beta");
  ok("user restart cancels the pending retry", timers.retryTimer.running === false);
  ok("user restart resets the streak", ctx.generatorRetries === 0);
  ok("user restart starts the generator immediately", env.player.running === true);
  env.playerExit(1);
  ok("fresh budget after user restart",
     timers.retryTimer.interval === 500 && ctx.generatorRetries === 1);
}

// Stop and mute cancel pending retries; passive updates must not bypass the
// backoff; an explicit user toggle may.
{
  const env = loadService();
  const { ctx, timers } = env;
  ctx.playing = true;
  env.playerExit(1);
  ok("pending before stop", timers.retryTimer.running === true);
  ctx.stop();
  ok("stop cancels the pending retry", timers.retryTimer.running === false);
  ok("stop clears audio state",
     ctx.playing === false && ctx.noiseLive === false
     && ctx.rainLive === false && ctx.timerArmed === false);
  timers.retryTimer.trigger();
  ok("no respawn after cancelled retry", env.player.running === false);

  ctx.playing = true;
  env.playerExit(1);
  ok("pending before mute", timers.retryTimer.running === true);
  ctx.muteAll();
  ok("mute cancels the pending retry", timers.retryTimer.running === false);
  timers.retryTimer.trigger();
  ok("no respawn after mute-cancelled retry", env.player.running === false);
}

// Turning off the last active sound individually must not leave a pending
// crash retry armed: the player is already gone in that state, so an early
// return would let the retry respawn a generator for a silenced mix. Beds
// that are still sounding keep their retry.
{
  const env = loadService();
  const { ctx, timers, playerWrites } = env;

  // Noise is the only thing sounding, and its generator crashed.
  ctx.toggleNoise();
  ok("noise alone starts the generator", env.player.running === true);
  env.playerExit(1);
  ok("crash leaves a retry pending", timers.retryTimer.running === true);

  // The user turns that last bed off on its own (no hard stop).
  ctx.toggleNoise();
  ok("nothing is sounding after the last bed is turned off",
     ctx.playing === false && ctx.noiseLive === false
     && ctx.rainLive === false);
  ok("turning off the last sound cancels the pending retry",
     timers.retryTimer.running === false);
  timers.retryTimer.trigger();
  // The streak itself is left alone (as with stop()/muteAll()); the next
  // explicit user start resets it.
  ok("no respawn for the silenced mix", env.player.running === false);

  // The running-generator path is unchanged: the mix is still faded and
  // STOPped, and no retry is armed by a normal stop.
  ctx.toggleRain();
  ok("rain alone starts the generator", env.player.running === true);
  playerWrites.length = 0;
  ctx.toggleRain();
  ok("turning off the last sound stops a running generator",
     playerWrites.indexOf("TONES off\nNOISE off\nRAIN off\nSTOP\n") >= 0);
  ok("a normal stop arms no retry", timers.retryTimer.running === false);
}

// A retry stays pending while another bed is still sounding, so the
// generator comes back for the audible part of the mix.
{
  const env = loadService();
  const { ctx, timers } = env;
  ctx.toggleNoise();
  ctx.play("delta");
  ok("noise and tones share one generator", env.player.running === true);
  env.playerExit(1);
  ok("crash leaves a retry pending", timers.retryTimer.running === true);
  ctx.setNoise(false);
  ok("retry survives while another bed still sounds",
     timers.retryTimer.running === true);
  timers.retryTimer.trigger();
  ok("pending retry still respawns for the audible bed",
     env.player.running === true);
}

// While a retry is pending, passive updates (volume/mode/mask) must not
// start the generator; a user toggle may.
{
  const env = loadService();
  const { ctx, timers } = env;
  ctx.playing = true;
  env.playerExit(1);
  ctx.setMasterVolume(0.5);
  ctx.setMode("isochronic");
  ctx.setMaskFreq(8000);
  ok("passive updates do not start the generator", env.player.running === false);
  ctx.toggleNoise();
  ok("user toggle starts the generator", env.player.running === true);
  ok("user toggle cancels the pending retry", timers.retryTimer.running === false);
  ok("user toggle resets the streak", ctx.generatorRetries === 0);
}

// Exit code 3 (fade-out timer expiry): clean stop, no respawn, streak reset.
{
  const env = loadService();
  const { ctx, timers, qtCallLater } = env;
  ctx.playing = true;
  ctx.noiseLive = true;
  ctx.rainLive = true;
  ctx.timerArmed = true;
  ctx.timerMinutes = 30;
  ctx.muted = true;
  ctx.snapPlaying = true;
  ctx.snapNoise = true;
  ctx.snapRain = true;
  env.playerExit(1);            // crash first: streak 1, retry pending
  timers.retryTimer.trigger();  // respawn; then the fade-out timer expires
  env.playerExit(3);
  ok("timer expiry clears bed state",
     ctx.playing === false && ctx.noiseLive === false && ctx.rainLive === false);
  ok("timer expiry clears timer state",
     ctx.timerArmed === false && ctx.timerMinutes === 0);
  ok("timer expiry clears mute snapshots",
     ctx.muted === false && ctx.snapPlaying === false
     && ctx.snapNoise === false && ctx.snapRain === false);
  ok("timer expiry does not respawn",
     timers.retryTimer.running === false && env.player.running === false);
  ok("timer expiry resets the streak", ctx.generatorRetries === 0);
  ok("timer expiry uses no Qt.callLater", qtCallLater.length === 0);
}

// Reset: never starts a stopped service; resets the failure streak; leaves
// a pending retry (the preserved mix) alone.
{
  const env = loadService();
  const { ctx, timers } = env;
  ctx.carrierHz = 300;
  ctx.resetDefaults();
  ok("reset never starts a stopped service", env.player.running === false);
  ok("reset restores defaults",
     ctx.carrierHz === env.beats.DEFAULT_CARRIER
     && ctx.toneMode === env.beats.DEFAULT_MODE);

  ctx.playing = true;
  env.playerExit(1);
  ok("pending before reset", timers.retryTimer.running === true);
  ctx.carrierHz = 300;
  ctx.resetDefaults();
  ok("reset resets the failure streak", ctx.generatorRetries === 0);
  ok("reset leaves the pending retry alone", timers.retryTimer.running === true);
  timers.retryTimer.trigger();
  ok("pending retry still respawns after reset", env.player.running === true);
}

// M1: fade-out timer cap — finite values above 24 h clamp to
// maxTimerMinutes; inf/nan/negative are ignored without touching state;
// 0/off/none still cancel.
{
  const env = loadService();
  const { ctx, playerWrites } = env;
  ok("service timer cap is 24 h", ctx.maxTimerMinutes === 1440);

  // Start the generator so setTimer reports TIMER lines to it.
  ctx.playing = true;
  env.player.running = true;
  playerWrites.length = 0;

  ctx.setTimer(30);
  ok("normal timer armed",
     ctx.timerMinutes === 30 && ctx.timerArmed === true
     && playerWrites[playerWrites.length - 1] === "TIMER 30\n");

  ctx.setTimer(999999);
  ok("huge timer clamped to the cap",
     ctx.timerMinutes === 1440 && ctx.timerArmed === true
     && playerWrites[playerWrites.length - 1] === "TIMER 1440\n");

  ctx.setTimer(1440);
  ok("timer at the cap kept", ctx.timerMinutes === 1440);
  ctx.setTimer(1440.5);
  ok("timer just over the cap clamped", ctx.timerMinutes === 1440);
  ctx.setTimer(0.5);
  ok("fractional timer preserved", ctx.timerMinutes === 0.5);

  // Non-finite and negative input: ignored, existing timer untouched.
  ctx.setTimer("inf");
  ok("inf timer ignored, state unchanged", ctx.timerMinutes === 0.5);
  ctx.setTimer("nan");
  ok("nan timer ignored, state unchanged", ctx.timerMinutes === 0.5);
  ctx.setTimer(Infinity);
  ok("Infinity ignored, state unchanged", ctx.timerMinutes === 0.5);
  ctx.setTimer(-5);
  ok("negative timer ignored, state unchanged", ctx.timerMinutes === 0.5);

  // Cancellation spellings still clear/disarm the timer.
  let cancelOk = true;
  for (const c of ["0", "0.0", "off", "OFF", "none", "None", "  off  "]) {
    ctx.setTimer(30);
    ctx.setTimer(c);
    if (!(ctx.timerMinutes === 0 && ctx.timerArmed === false)) cancelOk = false;
  }
  ok("0/off/none cancel the timer", cancelOk);
  playerWrites.length = 0;
  ctx.setTimer(30);
  ctx.setTimer("off");
  ok("cancel reports TIMER off to a running generator",
     playerWrites.indexOf("TIMER off\n") >= 0);
}

// I5: status headphones reflects the tone mode — binaural needs
// headphones; isochronic works on speakers.
{
  const env = loadService();
  const { ctx } = env;
  ctx.toneMode = "binaural";
  let st = JSON.parse(ctx.statusJson());
  ok("status headphones true in binaural mode",
     st.headphones === true && st.mode === "binaural");
  ctx.toneMode = "isochronic";
  st = JSON.parse(ctx.statusJson());
  ok("status headphones false in isochronic mode",
     st.headphones === false && st.mode === "isochronic");
}

console.log(pass + " passed, " + fail + " failed");
process.exit(fail ? 1 : 0);
