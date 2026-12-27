#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

function load(name) {
  const src = fs.readFileSync(path.join(__dirname, "..", name), "utf8")
    .split("\n")
    .filter((l) => !l.trim().startsWith(".pragma") && !l.trim().startsWith(".import"))
    .join("\n");
  const sandbox = { console };
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: name });
  return sandbox;
}

const B = load("Beats.js");
let pass = 0, fail = 0;
function ok(name, cond) {
  if (cond) { pass++; console.log("PASS " + name); }
  else { fail++; console.log("FAIL " + name); }
}

ok("eight presets", B.PRESETS.length === 8);
ok("alpha is the example", (() => {
  const p = B.presetById("alpha");
  return p && p.name === "Alpha" && p.effect === "Creative work" && p.beat === 10;
})());
ok("focus preset", (() => {
  const p = B.presetById("focus");
  return p && p.name === "Focus" && p.effect === "Steady attention"
    && p.beat === 16 && p.kind === "focus";
})());
ok("breathe preset", (() => {
  const p = B.presetById("breathe");
  return p && p.name === "Breathe" && p.effect === "Slow breathing"
    && p.beat === 0.1 && p.kind === "breathe";
})());
ok("six tone presets marked tones", (() => {
  const tones = ["delta", "theta", "alpha", "smr", "beta", "gamma"];
  return tones.every((id) => {
    const p = B.presetById(id);
    return p && (p.kind === "tones" || p.kind === undefined);
  }) && B.PRESETS.filter((p) => p.kind === "tones").length === 6;
})());
ok("gateway-range carrier", B.DEFAULT_CARRIER >= 60 && B.DEFAULT_CARRIER <= 500);
ok("default carrier 200", B.DEFAULT_CARRIER === 200);
ok("carrier band 60-500", B.MIN_CARRIER === 60 && B.MAX_CARRIER === 500);
ok("clampCarrier floors", B.clampCarrier(50) === 60);
ok("clampCarrier ceilings", B.clampCarrier(600) === 500);
ok("clampCarrier default", B.clampCarrier(null) === 200);
ok("config carrier default", B.config(null).carrier === 200);
ok("config carrier from entry", B.config({ carrier: 150 }).carrier === 150);
ok("config carrier clamped", B.config({ carrier: 999 }).carrier === 500);
ok("levelFromCarrier ends", B.levelFromCarrier(60) === 0 && B.levelFromCarrier(500) === 1);
ok("carrierFromLevel mid", Math.abs(B.carrierFromLevel(0.5) - 280) < 1e-9);
ok("default preset is delta", B.defaultPreset().id === "delta");
ok("unknown preset falls back", B.resolvePreset("nope").id === "delta");
ok("beat label integer", B.beatLabel(10) === "10 Hz");
ok("beat label schumann", B.beatLabel(7.83) === "7.83 Hz");
ok("beat label breathe 0.1", B.beatLabel(0.1) === "0.1 Hz");
ok("beat label focus 16", B.beatLabel(16) === "16 Hz");
ok("mode defaults binaural", B.config(null).mode === "binaural");
ok("mode parses isochronic", B.config({ mode: "isochronic" }).mode === "isochronic");
ok("mode case-insensitive", B.config({ mode: "ISOCHRONIC" }).mode === "isochronic");
ok("mode unknown falls back", B.config({ mode: "bogus" }).mode === "binaural");
ok("mode missing falls back", B.config({}).mode === "binaural");
ok("noise color defaults brown", B.config(null).noiseColor === "brown");
ok("noise color from entry", B.config({ noiseColor: "gray" }).noiseColor === "gray");
ok("noise color case-insensitive", B.config({ noiseColor: "MASK" }).noiseColor === "mask");
ok("noise color unknown falls back", B.config({ noiseColor: "bogus" }).noiseColor === "brown");
ok("noise color missing falls back", B.config({}).noiseColor === "brown");
ok("six noise colors ordered", B.NOISE_COLORS.join(",") === "brown,pink,white,gray,mask,notch");
ok("mask freq defaults 6000", B.config(null).maskFreq === 6000);
ok("mask freq from entry", B.config({ maskFreq: 3000 }).maskFreq === 3000);
ok("mask freq clamped both ways", B.config({ maskFreq: 99999 }).maskFreq === 12000
  && B.config({ maskFreq: 10 }).maskFreq === 2000);
ok("mask freq non-numeric falls back", B.config({ maskFreq: "abc" }).maskFreq === 6000);
ok("mask freq band", B.MIN_MASK_FREQ === 2000 && B.MAX_MASK_FREQ === 12000
  && B.MASK_FREQ_STEP === 500);
ok("nextNoiseColor wraps forward", B.nextNoiseColor("brown", 1) === "pink"
  && B.nextNoiseColor("notch", 1) === "brown");
ok("nextNoiseColor wraps backward", B.nextNoiseColor("brown", -1) === "notch"
  && B.nextNoiseColor("pink", -1) === "brown");
ok("nextNoiseColor multi-step", B.nextNoiseColor("brown", 3) === "gray"
  && B.nextNoiseColor("gray", -3) === "brown");
ok("nextNoiseColor unknown current starts at brown", B.nextNoiseColor("nope", 1) === "pink");
ok("noise defaults on", B.config(null).noise === true);
ok("rain defaults off", B.config(null).rain === false);
ok("volume defaults full", B.config(null).volume === 1);
ok("volume from fraction", B.config({ volume: 0.4 }).volume === 0.4);
ok("clampVolume nudge past full", B.clampVolume(1.05) === 1);
ok("clampVolume floors", B.clampVolume(-0.2) === 0);
ok("clampVolume percent 80", Math.abs(B.clampVolume(80) - 0.8) < 1e-9);
ok("volume from percent", Math.abs(B.config({ volume: 80 }).volume - 0.8) < 1e-9);
ok("noise volume defaults full", B.config(null).noiseVolume === 1);
ok("rain volume from percent", Math.abs(B.config({ rainVolume: 40 }).rainVolume - 0.4) < 1e-9);
ok("noise can be off", B.config({ noise: false }).noise === false);
ok("preset from entry", B.config({ preset: "theta" }).preset === "theta");
ok("findEntry in bar layout", (() => {
  const cfg = { bar: { layout: { right: [{ id: "utrumsit.brainwaves", preset: "beta", noise: false }] } } };
  const e = B.findEntry(cfg, "utrumsit.brainwaves");
  return e && e.preset === "beta" && e.noise === false;
})());
ok("beats are unique, first six ordered", (() => {
  const beats = B.PRESETS.map((p) => p.beat);
  for (let i = 1; i < 6; i++) if (!(beats[i] > beats[i - 1])) return false;
  return new Set(beats).size === 8;
})());
ok("every preset has a short effect", B.PRESETS.every((p) => p.effect.split(" ").length <= 2));
ok("beta is 20 Hz", B.presetById("beta").beat === 20);
ok("dropped focus10 and schumann", !B.presetById("focus10") && !B.presetById("schumann"));
ok("left column row-major", (() => {
  const ids = B.column(null, 0).map((p) => p.id);
  return ids.join(",") === "delta,alpha,beta,focus";
})());
ok("right column row-major", (() => {
  const ids = B.column(null, 1).map((p) => p.id);
  return ids.join(",") === "theta,smr,gamma,breathe";
})());
ok("columns split eight evenly", B.column(null, 0).length === 4 && B.column(null, 1).length === 4);

// L6: bool() is case-insensitive and whitespace-tolerant for strings.
ok("bool false strings case-insensitive",
   B.bool("false") === false && B.bool("FALSE") === false && B.bool("False") === false);
ok("bool zero/off/no strings false",
   B.bool("0") === false && B.bool("OFF") === false && B.bool("No") === false);
ok("bool true strings case-insensitive",
   B.bool("true") === true && B.bool("TRUE") === true && B.bool("On") === true
   && B.bool("YES") === true && B.bool("1") === true);
ok("bool trims whitespace",
   B.bool("  false  ") === false && B.bool("\tOFF\n") === false
   && B.bool(" true ") === true);
ok("bool unrecognized string stays true (previous behavior)",
   B.bool("maybe") === true && B.bool("") === true && B.bool("2") === true);
ok("bool numbers unchanged", B.bool(0) === false && B.bool(1) === true && B.bool(42) === true);
ok("bool booleans unchanged", B.bool(true) === true && B.bool(false) === false);
ok("bool undefined/null keep fallback",
   B.bool(undefined, true) === true && B.bool(undefined, false) === false
   && B.bool(null, true) === true && B.bool(null, false) === false);
ok("config uses case-insensitive bool",
   B.config({ noise: "OFF" }).noise === false
   && B.config({ rain: "ON" }).rain === true
   && B.config({ noise: " No " }).noise === false);

console.log(pass + " passed, " + fail + " failed");
process.exit(fail ? 1 : 0);
