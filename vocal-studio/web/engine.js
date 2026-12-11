/* One Take Studio - in-browser mix & master engine.
   Same steps as engine.py, written in plain JavaScript so it runs on a phone
   with no server. Runs inside a Web Worker so the page never freezes.
   Every filter/compressor/limiter here is hand-written (no hidden auto-gain). */
"use strict";
var SR = 44100;

var STYLES = {
  clean:   { label: "Clean / Natural", presence: 2.0, air: 2.0, warmth: 0.0, verb: 0.08, room: 0.25, delay: 0.0,  ratio: 3.0, over: 2.0 },
  trap:    { label: "Trap",            presence: 3.0, air: 4.0, warmth: -1.0, verb: 0.10, room: 0.35, delay: 0.12, ratio: 4.5, over: 2.5 },
  boombap: { label: "Boom Bap",        presence: 2.5, air: 0.5, warmth: 1.5, verb: 0.05, room: 0.2,  delay: 0.0,  ratio: 4.0, over: 3.0 },
  melodic: { label: "Melodic / R&B",   presence: 2.0, air: 3.5, warmth: 0.5, verb: 0.18, room: 0.6,  delay: 0.15, ratio: 3.0, over: 1.5 }
};
var TARGETS = { streaming: [-14, "Streaming (-14 LUFS)"], loud: [-9, "Loud (-9 LUFS)"] };

/* ---------------- small math helpers ---------------- */
function dB(x) { return 20 * Math.log10(Math.max(x, 1e-9)); }
function clamp(x, a, b) { return Math.min(b, Math.max(a, x)); }
function percentile(arr, p) {
  var s = Float64Array.from(arr).sort();
  if (!s.length) return -120;
  var i = (s.length - 1) * p / 100, lo = Math.floor(i), hi = Math.ceil(i);
  return s[lo] + (s[hi] - s[lo]) * (i - lo);
}
function frameRmsDb(x, win, hop) {
  win = win || 2048; hop = hop || 512;
  var n = Math.max(1, 1 + Math.floor((x.length - win) / hop)), out = new Float64Array(n);
  for (var f = 0; f < n; f++) {
    var s = 0, o = f * hop, e = Math.min(x.length, o + win);
    for (var i = o; i < e; i++) s += x[i] * x[i];
    out[f] = dB(Math.sqrt(s / Math.max(1, e - o) + 1e-12));
  }
  return out;
}

/* ---------------- biquad filters (RBJ cookbook) ---------------- */
function biquad(type, f, gainDb, Q) {
  var w = 2 * Math.PI * f / SR, c = Math.cos(w), s = Math.sin(w), al = s / (2 * Q);
  var A = Math.pow(10, gainDb / 40), sq = 2 * Math.sqrt(A) * al, b0, b1, b2, a0, a1, a2;
  if (type === "hp") { b0 = (1 + c) / 2; b1 = -(1 + c); b2 = b0; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al; }
  else if (type === "lp") { b0 = (1 - c) / 2; b1 = 1 - c; b2 = b0; a0 = 1 + al; a1 = -2 * c; a2 = 1 - al; }
  else if (type === "peak") { b0 = 1 + al * A; b1 = -2 * c; b2 = 1 - al * A; a0 = 1 + al / A; a1 = -2 * c; a2 = 1 - al / A; }
  else if (type === "lowshelf") {
    b0 = A * ((A + 1) - (A - 1) * c + sq); b1 = 2 * A * ((A - 1) - (A + 1) * c); b2 = A * ((A + 1) - (A - 1) * c - sq);
    a0 = (A + 1) + (A - 1) * c + sq; a1 = -2 * ((A - 1) + (A + 1) * c); a2 = (A + 1) + (A - 1) * c - sq;
  } else { // highshelf
    b0 = A * ((A + 1) + (A - 1) * c + sq); b1 = -2 * A * ((A - 1) + (A + 1) * c); b2 = A * ((A + 1) + (A - 1) * c - sq);
    a0 = (A + 1) - (A - 1) * c + sq; a1 = 2 * ((A - 1) - (A + 1) * c); a2 = (A + 1) - (A - 1) * c - sq;
  }
  return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0];
}
function filt(x, co) { // returns new array
  var y = new Float32Array(x.length), b0 = co[0], b1 = co[1], b2 = co[2], a1 = co[3], a2 = co[4];
  var x1 = 0, x2 = 0, y1 = 0, y2 = 0;
  for (var i = 0; i < x.length; i++) {
    var v = b0 * x[i] + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
    x2 = x1; x1 = x[i]; y2 = y1; y1 = v; y[i] = v;
  }
  return y;
}
function chain(x, list) { for (var i = 0; i < list.length; i++) x = filt(x, list[i]); return x; }
function filtfilt(x, list) { // zero-phase: forward, then backward
  var y = chain(x, list); y.reverse(); y = chain(y, list); y.reverse(); return y;
}

/* ---------------- FFT (radix-2, in place) ---------------- */
function fft(re, im) {
  var n = re.length, i, j = 0, k, t;
  for (i = 1; i < n; i++) {
    var bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
  }
  for (var len = 2; len <= n; len <<= 1) {
    var ang = -2 * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
    for (i = 0; i < n; i += len) {
      var cr = 1, ci = 0;
      for (k = 0; k < len / 2; k++) {
        var a = i + k, b = a + len / 2;
        var xr = re[b] * cr - im[b] * ci, xi = re[b] * ci + im[b] * cr;
        re[b] = re[a] - xr; im[b] = im[a] - xi; re[a] += xr; im[a] += xi;
        t = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = t;
      }
    }
  }
}
function hann(n) { var w = new Float64Array(n); for (var i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / n); return w; }

/* Average power spectrum (first 60 s) -> relative energy in a band, in dB */
function spectrum(x) {
  var N = 4096, w = hann(N), acc = new Float64Array(N / 2 + 1), re = new Float64Array(N), im = new Float64Array(N);
  var end = Math.min(x.length, SR * 60), count = 0;
  for (var o = 0; o + N <= end; o += N / 2) {
    for (var i = 0; i < N; i++) { re[i] = x[o + i] * w[i]; im[i] = 0; }
    fft(re, im);
    for (i = 0; i <= N / 2; i++) acc[i] += re[i] * re[i] + im[i] * im[i];
    count++;
  }
  if (!count) acc[1] = 1;
  return acc;
}
function bandDb(spec, lo, hi) {
  var N = (spec.length - 1) * 2, tot = 1e-12, sel = 0;
  for (var i = 0; i < spec.length; i++) { var f = i * SR / N; tot += spec[i]; if (f >= lo && f < hi) sel += spec[i]; }
  return 10 * Math.log10(sel / tot + 1e-12);
}

/* ---------------- noise removal (spectral gate) ---------------- */
function denoise(x, strength, onProgress) {
  var N = 2048, H = 512, w = hann(N), bins = N / 2 + 1;
  var frames = Math.max(1, Math.ceil((x.length) / H) + 1);
  var pad = new Float32Array(frames * H + N); pad.set(x, N / 2);
  // 1. learn what the noise sounds like from the quietest 10% of moments
  var energies = new Float64Array(frames);
  for (var f = 0; f < frames; f++) { var s = 0; for (var i = 0; i < N; i++) { var v = pad[f * H + i]; s += v * v; } energies[f] = s; }
  var cut = percentile(energies, 10), noise = new Float64Array(bins), nCount = 0;
  var re = new Float64Array(N), im = new Float64Array(N);
  for (f = 0; f < frames; f++) {
    if (energies[f] > cut) continue;
    for (i = 0; i < N; i++) { re[i] = pad[f * H + i] * w[i]; im[i] = 0; }
    fft(re, im);
    for (i = 0; i < bins; i++) noise[i] += Math.hypot(re[i], im[i]);
    nCount++;
  }
  for (i = 0; i < bins; i++) noise[i] = noise[i] / Math.max(1, nCount) * 1.8;
  // 2. per moment and per pitch: keep what's louder than noise, turn down the rest
  var out = new Float64Array(pad.length), norm = new Float64Array(pad.length);
  var prevMask = new Float64Array(bins).fill(1), floor = 1 - strength * 0.95;
  for (f = 0; f < frames; f++) {
    for (i = 0; i < N; i++) { re[i] = pad[f * H + i] * w[i]; im[i] = 0; }
    fft(re, im);
    for (i = 0; i < bins; i++) {
      var mag = Math.hypot(re[i], im[i]) + 1e-12, r = noise[i] / mag;
      var g = Math.max(floor, 1 - strength * r * r);
      g = Math.sqrt(g);
      g = 0.5 * g + 0.5 * prevMask[i]; // smooth over time -> no "watery" artifacts
      prevMask[i] = g;
      re[i] *= g; im[i] *= g;
      if (i > 0 && i < N / 2) { re[N - i] = re[i]; im[N - i] = -im[i]; }
    }
    for (i = 0; i < N; i++) im[i] = -im[i];
    fft(re, im); // inverse via conjugate trick
    for (i = 0; i < N; i++) { var idx = f * H + i; out[idx] += re[i] / N * w[i]; norm[idx] += w[i] * w[i]; }
    if (onProgress && f % 400 === 0) onProgress(f / frames);
  }
  var y = new Float32Array(x.length);
  for (i = 0; i < x.length; i++) { var k = i + N / 2; y[i] = norm[k] > 1e-6 ? out[k] / norm[k] : 0; }
  return y;
}

/* ---------------- beat-bleed removal (recorded with the beat out loud) ----------------
   We know exactly what beat was playing, so:
   1. find WHEN it shows up in the vocal recording (cross-correlation),
   2. learn how the room + speaker changed it (one filter per pitch),
   3. subtract that copy of the beat, then turn down what's left of it.            */
function nextPow2(n) { var p = 1; while (p < n) p <<= 1; return p; }
function findLag(voc, beat, maxLagSec) {
  // compare the first 20 s; positive lag = beat shows up later in the vocal recording
  var len = Math.min(voc.length, beat.length, SR * 20), maxLag = Math.round(maxLagSec * SR);
  var N = nextPow2(len + maxLag * 2), ar = new Float64Array(N), ai = new Float64Array(N), br = new Float64Array(N), bi = new Float64Array(N);
  for (var i = 0; i < len; i++) { ar[i] = voc[i]; br[i] = beat[i]; }
  fft(ar, ai); fft(br, bi);
  for (i = 0; i < N; i++) { // A * conj(B), whitened (PHAT) so the sharp peak stands out
    var re = ar[i] * br[i] + ai[i] * bi[i], im = ai[i] * br[i] - ar[i] * bi[i], m = Math.hypot(re, im) + 1e-12;
    ar[i] = re / m; ai[i] = -im / m; // conjugate for inverse-via-forward
  }
  fft(ar, ai);
  var best = 0, bestV = -Infinity, sum = 0;
  for (var l = -Math.round(0.2 * SR); l <= maxLag; l++) {
    var v = ar[(l + N) % N] / N; sum += Math.abs(v);
    if (v > bestV) { bestV = v; best = l; }
  }
  var avg = sum / (maxLag + Math.round(0.2 * SR) + 1);
  return { lag: best, confidence: bestV / (avg + 1e-12) };
}
function debleed(voc, beatMono, lag) {
  var Nf = 4096, H = 1024, w = hann(Nf), bins = Nf / 2 + 1, n = voc.length;
  var b = new Float32Array(n); // beat moved to where it sits in the recording
  for (var i = 0; i < n; i++) { var j = i - lag; if (j >= 0 && j < beatMono.length) b[i] = beatMono[j]; }
  var frames = Math.ceil(n / H) + 1, padV = new Float32Array(frames * H + Nf), padB = new Float32Array(frames * H + Nf);
  padV.set(voc, Nf / 2); padB.set(b, Nf / 2);
  var vr = new Float64Array(Nf), vi = new Float64Array(Nf), br = new Float64Array(Nf), bi = new Float64Array(Nf);
  var sxr = new Float64Array(bins), sxi = new Float64Array(bins), sbb = new Float64Array(bins);
  function load(f) {
    for (var k = 0; k < Nf; k++) { vr[k] = padV[f * H + k] * w[k]; vi[k] = 0; br[k] = padB[f * H + k] * w[k]; bi[k] = 0; }
    fft(vr, vi); fft(br, bi);
  }
  // pass 1: how loud / how colored is the beat inside the recording, per pitch
  for (var f = 0; f < frames; f++) {
    load(f);
    for (var k = 0; k < bins; k++) {
      sxr[k] += vr[k] * br[k] + vi[k] * bi[k]; sxi[k] += vi[k] * br[k] - vr[k] * bi[k];
      sbb[k] += br[k] * br[k] + bi[k] * bi[k];
    }
  }
  var hr = new Float64Array(bins), hi = new Float64Array(bins);
  for (k = 0; k < bins; k++) { hr[k] = sxr[k] / (sbb[k] + 1e-9); hi[k] = sxi[k] / (sbb[k] + 1e-9); }
  // pass 2: subtract the predicted beat, then gently turn down leftovers
  var out = new Float64Array(padV.length), norm = new Float64Array(padV.length), prev = new Float64Array(bins).fill(1);
  var eBefore = 0, eAfter = 0;
  for (f = 0; f < frames; f++) {
    load(f);
    for (k = 0; k < bins; k++) {
      var pr = hr[k] * br[k] - hi[k] * bi[k], pi = hr[k] * bi[k] + hi[k] * br[k];  // predicted bleed
      var er = vr[k] - pr, ei = vi[k] - pi;
      var pm = pr * pr + pi * pi, em = er * er + ei * ei + 1e-12;
      var g = Math.sqrt(Math.max(0.12, 1 - 1.2 * pm / em));
      g = 0.6 * g + 0.4 * prev[k]; prev[k] = g;
      er *= g; ei *= g;
      eBefore += vr[k] * vr[k] + vi[k] * vi[k]; eAfter += er * er + ei * ei;
      vr[k] = er; vi[k] = ei;
      if (k > 0 && k < Nf / 2) { vr[Nf - k] = er; vi[Nf - k] = -ei; }
    }
    for (k = 0; k < Nf; k++) vi[k] = -vi[k];
    fft(vr, vi);
    for (k = 0; k < Nf; k++) { var idx = f * H + k; out[idx] += vr[k] / Nf * w[k]; norm[idx] += w[k] * w[k]; }
  }
  var y = new Float32Array(n);
  for (i = 0; i < n; i++) { var q = i + Nf / 2; y[i] = norm[q] > 1e-6 ? out[q] / norm[q] : 0; }
  return { audio: y, removedDb: 10 * Math.log10((eBefore + 1e-12) / (eAfter + 1e-12)) };
}

/* ---------------- dynamics (hand-written, no auto-gain) ---------------- */
function detectorDb(x, ms) { // smoothed RMS level of each sample, in dB
  var a = Math.exp(-1 / (ms / 1000 * SR)), p = 0, out = new Float32Array(x.length);
  for (var i = 0; i < x.length; i++) { p = a * p + (1 - a) * x[i] * x[i]; out[i] = 10 * Math.log10(p + 1e-12); }
  return out;
}
function compress(x, thr, ratio, attMs, relMs) {
  var lvl = detectorDb(x, 5), aA = Math.exp(-1 / (attMs / 1000 * SR)), aR = Math.exp(-1 / (relMs / 1000 * SR));
  var g = 0, y = new Float32Array(x.length);
  for (var i = 0; i < x.length; i++) {
    var want = Math.min(0, (thr - lvl[i]) * (1 - 1 / ratio));
    g = want < g ? aA * g + (1 - aA) * want : aR * g + (1 - aR) * want;
    y[i] = x[i] * Math.pow(10, g / 20);
  }
  return y;
}
function expand(x, thr, ratio, attMs, relMs) { // gentle gate: turns quiet parts DOWN, not off
  var lvl = detectorDb(x, 10), aA = Math.exp(-1 / (attMs / 1000 * SR)), aR = Math.exp(-1 / (relMs / 1000 * SR));
  var g = 0, y = new Float32Array(x.length);
  for (var i = 0; i < x.length; i++) {
    var want = lvl[i] < thr ? Math.max(-30, (lvl[i] - thr) * (ratio - 1)) : 0;
    g = want > g ? aA * g + (1 - aA) * want : aR * g + (1 - aR) * want;
    y[i] = x[i] * Math.pow(10, g / 20);
  }
  return y;
}

/* ---------------- loudness meter (ITU BS.1770 / LUFS) ---------------- */
function lufs(chans) {
  var kw = [biquad("highshelf", 1500, 4, Math.SQRT1_2), biquad("hp", 38, 0, 0.5)];
  var z = chans.map(function (c) { return chain(c, kw); });
  var blk = Math.round(0.4 * SR), step = Math.round(0.1 * SR), n = z[0].length, L = [], P = [];
  for (var o = 0; o + blk <= n; o += step) {
    var p = 0;
    for (var c = 0; c < z.length; c++) { var s = 0, a = z[c]; for (var i = o; i < o + blk; i++) s += a[i] * a[i]; p += s / blk; }
    P.push(p); L.push(-0.691 + 10 * Math.log10(p + 1e-20));
  }
  var g1 = P.filter(function (p, i) { return L[i] > -70; });
  if (!g1.length) return -70;
  var rel = -0.691 + 10 * Math.log10(g1.reduce(function (a, b) { return a + b; }, 0) / g1.length) - 10;
  var g2 = P.filter(function (p, i) { return L[i] > -70 && L[i] > rel; });
  if (!g2.length) return -70;
  return -0.691 + 10 * Math.log10(g2.reduce(function (a, b) { return a + b; }, 0) / g2.length);
}
function scale(chans, gDb) { var k = Math.pow(10, gDb / 20); return chans.map(function (c) { var y = new Float32Array(c.length); for (var i = 0; i < c.length; i++) y[i] = c[i] * k; return y; }); }

/* ---------------- look-ahead limiter: never goes over, adds no gain ---------------- */
function limit(chans, ceilDb) {
  var ceil = Math.pow(10, ceilDb / 20), n = chans[0].length, w = Math.max(2, Math.round(0.008 * SR));
  var need = new Float32Array(n);
  for (var i = 0; i < n; i++) { var pk = 0; for (var c = 0; c < chans.length; c++) pk = Math.max(pk, Math.abs(chans[c][i])); need[i] = Math.min(1, ceil / Math.max(pk, 1e-9)); }
  // sliding minimum over +/- w (monotonic queue)
  var mn = new Float32Array(n), q = new Int32Array(n + 2 * w + 1), h = 0, t = 0;
  for (var j = 0; j < n + w; j++) {
    if (j < n) { while (t > h && need[q[t - 1]] >= need[j]) t--; q[t++] = j; }
    var center = j - w;
    if (center >= 0) { while (q[h] < center - w) h++; mn[center] = need[q[h]]; }
  }
  // moving average of length w (each average only mixes values <= the need -> no overs)
  var cs = new Float64Array(n + 1); for (i = 0; i < n; i++) cs[i + 1] = cs[i] + mn[i];
  var half = Math.floor(w / 2), g = new Float32Array(n);
  for (i = 0; i < n; i++) { var a = Math.max(0, i - half), b = Math.min(n, a + w); g[i] = (cs[b] - cs[a]) / (b - a); }
  return chans.map(function (ch) { var y = new Float32Array(n); for (var i = 0; i < n; i++) y[i] = clamp(ch[i] * g[i], -ceil, ceil); return y; });
}

/* ---------------- reverb (Freeverb) and delay ---------------- */
function freeverb(x, room, damp, spread) {
  var combs = [1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617], alls = [556, 441, 341, 225];
  var fb = room * 0.28 + 0.7, d1 = damp * 0.4, d2 = 1 - d1, n = x.length, out = new Float32Array(n);
  var cb = combs.map(function (l) { return { b: new Float32Array(l + spread), i: 0, s: 0 }; });
  var ab = alls.map(function (l) { return { b: new Float32Array(l + spread), i: 0 }; });
  for (var k = 0; k < n; k++) {
    var inp = x[k] * 0.015, acc = 0;
    for (var c = 0; c < 8; c++) {
      var C = cb[c], o = C.b[C.i]; C.s = o * d2 + C.s * d1; C.b[C.i] = inp + C.s * fb;
      if (++C.i >= C.b.length) C.i = 0; acc += o;
    }
    for (var a = 0; a < 4; a++) {
      var A = ab[a], bo = A.b[A.i], v = -acc + bo; A.b[A.i] = acc + bo * 0.5;
      if (++A.i >= A.b.length) A.i = 0; acc = v;
    }
    out[k] = acc * 3;
  }
  return out;
}
function delay(x, sec, fbk) {
  var d = Math.round(sec * SR), y = new Float32Array(x.length);
  for (var i = d; i < x.length; i++) y[i] = x[i - d] + fbk * y[i - d];
  return y;
}

/* ================= THE PIPELINE ================= */
function run(vocalChans, beatChans, opt, progress) {
  progress = progress || function () {};
  var style = STYLES[opt.style] || STYLES.clean, tg = TARGETS[opt.loudness] || TARGETS.streaming;
  var steps = [], stats = { style: style.label, target: tg[1] };
  function add(stage, what, why) { steps.push({ stage: stage, what: what, why: why }); }
  var hasBeat = !!beatChans;
  stats.seconds = +(vocalChans[0].length / SR).toFixed(1);

  /* ---- CLEANUP ---- */
  progress("Listening to your vocal…", 0.05);
  var n = vocalChans[0].length, mono = new Float32Array(n);
  for (var c = 0; c < vocalChans.length; c++) for (var i = 0; i < n; i++) mono[i] += vocalChans[c][i] / vocalChans.length;
  add("Cleanup", "Turned the vocal into one centered track", "Lead vocals sit dead-center in pro mixes so they hit hard in both speakers.");

  // fallback timing from the recorder (when the beat started after the mic), used if the beat can't be found in the vocal
  var autoShift = Math.round((opt.recOffsetMs || 0) / 1000 * SR);
  if (hasBeat && opt.bleed) {
    progress("Finding the beat inside your recording…", 0.06);
    var bm = new Float32Array(beatChans[0].length);
    for (c = 0; c < beatChans.length; c++) for (i = 0; i < bm.length; i++) bm[i] += beatChans[c][i] / beatChans.length;
    var fl = findLag(mono, bm, 1.5);
    stats.bleedConfidence = +fl.confidence.toFixed(1);
    if (fl.confidence > 30) { // no beat scores ~5; even a faint real leak scores 300+
      progress("Removing the beat that leaked into your mic…", 0.08);
      var db_ = debleed(mono, bm, fl.lag);
      mono = db_.audio; autoShift = -fl.lag;
      add("Cleanup", "Removed the beat that leaked into your mic",
        "You recorded with the beat playing out loud. We found that exact beat in your recording, matched how your room and speaker changed it, and subtracted it, so only your voice gets mixed.");
      add("Cleanup", "Lined your vocal up with the beat automatically (" + Math.round(fl.lag / SR * 1000) + " ms)",
        "Your phone's speaker and mic add a small delay. We measured it from the beat in your recording and took it back out.");
    } else {
      add("Cleanup", "Didn't find the beat in your vocal, so left it alone",
        "No beat bleed showed up in the recording (headphones or the phone's echo canceller already kept it out). Nothing to remove.");
    }
  }

  var r = frameRmsDb(mono), floorDb = percentile(r, 10), voiceDb = percentile(r, 90), snr = voiceDb - floorDb;
  stats.noiseGap = +snr.toFixed(1);
  if (voiceDb < -60) throw new Error("That file is basically silent. Check you picked the right recording.");

  if (snr < 45) {
    var st = clamp((45 - snr) / 30, 0.35, 0.9);
    progress("Removing background noise…", 0.1);
    mono = denoise(mono, st, function (p) { progress("Removing background noise…", 0.1 + p * 0.35); });
    add("Cleanup", "Removed background noise (" + Math.round(st * 100) + "% strength)",
      "Your voice was only " + Math.round(snr) + " dB louder than the room, so hiss, hum or fan noise was audible.");
  } else add("Cleanup", "Skipped noise removal", "Your recording is already clean (" + Math.round(snr) + " dB above the room noise).");

  progress("Cleaning up…", 0.5);
  mono = filtfilt(mono, [biquad("hp", 85, 0, 0.707)]);
  add("Cleanup", "Cut rumble below 85 Hz", "Voices don't live down there. It's mic bumps, AC rumble and traffic.");

  var trim = null;
  r = frameRmsDb(mono);
  var thr = floorDb + Math.max(6, snr * 0.25), first = -1, last = -1;
  for (i = 0; i < r.length; i++) if (r[i] > thr) { if (first < 0) first = i; last = i; }
  if (!hasBeat && first >= 0) {
    var s0 = Math.max(0, first * 512 - Math.round(0.15 * SR)), e0 = Math.min(mono.length, last * 512 + 2048 + Math.round(0.4 * SR));
    var cutSec = (s0 + (mono.length - e0)) / SR;
    if (cutSec > 0.3) {
      mono = mono.slice(s0, e0); trim = [s0, e0];
      add("Cleanup", "Trimmed " + cutSec.toFixed(1) + "s of dead air from the start and end", "So the song starts when you start, not when you hit record.");
    }
  }
  mono = expand(mono, clamp(floorDb + 8, -75, -35), 2, 2, 120);
  add("Cleanup", "Softened breaths and room sound between lines", "Keeps the gaps quiet without chopping your words off.");

  /* ---- MIX ---- */
  progress("Mixing: EQ…", 0.58);
  var sp = spectrum(mono), ref = bandDb(sp, 1000, 4000);
  var mud = bandDb(sp, 200, 450) - ref, boxy = bandDb(sp, 450, 900) - ref, harsh = bandDb(sp, 2500, 4500) - bandDb(sp, 1000, 2500);
  var eq = [], m = clamp((mud - 3) * 0.6, 0, 6), b = clamp((boxy - 1) * 0.5, 0, 4), pres = style.presence - clamp(harsh * 0.5, 0, 2.5);
  if (m > 0.5) { eq.push(biquad("peak", 300, -m, 1.0)); add("Mix", "Cut " + m.toFixed(1) + " dB of mud around 300 Hz", "Too much low-mid makes a voice sound muffled, like through a blanket."); }
  if (b > 0.5) { eq.push(biquad("peak", 650, -b, 1.4)); add("Mix", "Cut " + b.toFixed(1) + " dB of boxy sound around 650 Hz", "That's the closet or cardboard-box sound of untreated rooms."); }
  if (pres > 0.3) { eq.push(biquad("peak", 3200, pres, 0.9)); add("Mix", "Added " + pres.toFixed(1) + " dB of presence around 3.2 kHz", "This is where words get clear. It pushes the vocal to the front."); }
  if (style.air > 0) { eq.push(biquad("highshelf", 10000, style.air, 0.707)); add("Mix", "Added " + style.air.toFixed(1) + " dB of air above 10 kHz", "The crisp, expensive shine on top."); }
  if (style.warmth) { eq.push(biquad("lowshelf", 180, style.warmth, 0.707)); add("Mix", "Shaped the low end (" + (style.warmth > 0 ? "+" : "") + style.warmth.toFixed(1) + " dB)", "Matches the style you picked."); }
  mono = chain(mono, eq);

  progress("Mixing: compression…", 0.65);
  r = frameRmsDb(mono);
  var loudPart = percentile(r, 85), p30 = percentile(r, 30);
  var upper = Array.prototype.filter.call(r, function (v) { return v > p30; });
  var range = loudPart - percentile(upper, 20), ratio = style.ratio + clamp((range - 12) * 0.15, 0, 2);
  stats.range = +range.toFixed(1);
  mono = compress(mono, loudPart - 4, ratio, 8, 90);
  mono = compress(mono, loudPart - 1, 8, 1, 40);
  add("Mix", "Compressed in two stages (" + ratio.toFixed(1) + ":1, then a fast catch)",
    "Your loud and quiet words were " + Math.round(range) + " dB apart. Compression evens that out so every word lands and nothing jumps out.");

  progress("Mixing: de-essing…", 0.72);
  var sib = filtfilt(mono, [biquad("hp", 5000, 0, 0.707), biquad("lp", 9500, 0, 0.707)]);
  var se = detectorDb(sib, 3), be = detectorDb(mono, 3), diff = new Float32Array(mono.length);
  for (i = 0; i < mono.length; i++) diff[i] = se[i] - be[i];
  var lim = percentile(diff.filter(function (_, k) { return k % 16 === 0; }), 92), maxRed = 0, gs = 0;
  var aS = Math.exp(-1 / (0.003 * SR));
  for (i = 0; i < mono.length; i++) {
    var over = clamp(diff[i] - lim, 0, 12); if (over > maxRed) maxRed = over;
    gs = aS * gs + (1 - aS) * over;
    mono[i] = mono[i] - sib[i] + sib[i] * Math.pow(10, -gs / 20);
  }
  add("Mix", "Softened harsh S sounds (up to " + Math.round(maxRed) + " dB on the worst)", "Sharp S, SH and T sounds get painful once compression and EQ add brightness.");

  progress("Mixing: space…", 0.78);
  var L = Float32Array.from(mono), R = Float32Array.from(mono);
  if (style.verb > 0) {
    var hpIn = filt(mono, biquad("hp", 300, 0, 0.707));
    var vl = freeverb(hpIn, style.room, 0.6, 0), vr = freeverb(hpIn, style.room, 0.6, 23);
    for (i = 0; i < L.length; i++) { L[i] += vl[i] * style.verb; R[i] += vr[i] * style.verb; }
    add("Mix", "Added reverb (" + Math.round(style.verb * 100) + "% blend)", "A little room sound so the voice doesn't feel stuck in a closet.");
  }
  if (style.delay > 0) {
    var dl = delay(filt(mono, biquad("hp", 400, 0, 0.707)), 0.25, 0.25);
    for (i = 0; i < L.length; i++) { L[i] += dl[i] * style.delay; R[i] += dl[i] * style.delay; }
    add("Mix", "Added a quiet echo (" + Math.round(style.delay * 100) + "% blend)", "Fills space at the end of lines, common in this style.");
  }
  var mix = [L, R];

  /* ---- BEAT ---- */
  if (hasBeat) {
    progress("Putting you on the beat…", 0.83);
    var shift = autoShift + Math.round((opt.offsetMs || 0) / 1000 * SR);
    if (shift) {
      mix = mix.map(function (ch) {
        var y = new Float32Array(Math.max(1, ch.length + shift));
        if (shift > 0) y.set(ch, shift); else y.set(ch.subarray(-shift));
        return y;
      });
      if (opt.offsetMs) add("Mix", "Moved your vocal " + (opt.offsetMs > 0 ? "+" : "") + Math.round(opt.offsetMs) + " ms", "Your timing nudge.");
    }
    var bt = beatChans.length > 1 ? beatChans : [beatChans[0], beatChans[0]];
    bt = bt.map(function (ch) { return filt(ch, biquad("peak", 2500, -2, 0.8)); });
    var N2 = Math.max(mix[0].length, bt[0].length);
    function padTo(ch) { var y = new Float32Array(N2); y.set(ch); return y; }
    mix = mix.map(padTo); bt = bt.map(padTo);
    var vL = lufs(mix), bL = lufs(bt);
    mix = scale(mix, bL + style.over - vL);
    for (c = 0; c < 2; c++) for (i = 0; i < N2; i++) mix[c][i] += bt[c][i];
    add("Mix", "Carved a pocket for your voice in the beat and balanced the levels",
      "Dipped the beat 2 dB where words live and set your vocal " + style.over.toFixed(1) + " LU above it so the words cut through.");
  }

  /* ---- MASTER ---- */
  progress("Mastering…", 0.9);
  var pk = 0; mix.forEach(function (ch) { for (var i = 0; i < ch.length; i++) pk = Math.max(pk, Math.abs(ch[i])); });
  if (pk > 0) mix = scale(mix, dB(0.7 / pk));
  mix = mix.map(function (ch) { return filt(ch, biquad("highshelf", 12000, 1, 0.707)); });
  // stereo-linked glue compressor
  var link = new Float32Array(mix[0].length); for (i = 0; i < link.length; i++) link[i] = (mix[0][i] + mix[1][i]) / 2;
  var lv = detectorDb(link, 20), gg = 0, aA2 = Math.exp(-1 / (0.03 * SR)), aR2 = Math.exp(-1 / (0.2 * SR));
  for (i = 0; i < link.length; i++) {
    var want = Math.min(0, (-18 - lv[i]) * (1 - 1 / 1.8));
    gg = want < gg ? aA2 * gg + (1 - aA2) * want : aR2 * gg + (1 - aR2) * want;
    var k = Math.pow(10, gg / 20); mix[0][i] *= k; mix[1][i] *= k;
  }
  add("Master", "Glued the whole track together (gentle compression on everything)", "Makes vocal and beat feel like one record instead of two things stacked.");

  var out = mix;
  for (var it = 0; it < 4; it++) out = limit(scale(out, tg[0] - lufs(out)), -1);
  var fin = lufs(out), peak = 0; out.forEach(function (ch) { for (var i = 0; i < ch.length; i++) peak = Math.max(peak, Math.abs(ch[i])); });
  stats.lufs = +fin.toFixed(1); stats.peak = +dB(peak).toFixed(1);
  add("Master", "Made it release-loud: " + fin.toFixed(1) + " LUFS, peaks capped at -1 dB",
    "LUFS measures how loud it FEELS. This matches pro releases, and the limiter keeps it from ever distorting.");

  /* ---- BEFORE (same length, same loudness, for a fair A/B) ---- */
  progress("Making your before/after…", 0.96);
  var before = vocalChans.length > 1 ? [vocalChans[0], vocalChans[1]] : [vocalChans[0], vocalChans[0]];
  if (hasBeat) {
    var bb = beatChans.length > 1 ? beatChans : [beatChans[0], beatChans[0]], NB = Math.max(before[0].length, bb[0].length);
    before = [0, 1].map(function (c) { var y = new Float32Array(NB); y.set(before[c]); for (var i = 0; i < bb[c].length; i++) y[i] += bb[c][i]; return y; });
  }
  if (trim) before = before.map(function (ch) { return ch.slice(trim[0], trim[1]); });
  before = scale(before, fin - lufs(before));
  before = before.map(function (ch) { for (var i = 0; i < ch.length; i++) ch[i] = clamp(ch[i], -1, 1); return ch; });
  return { after: out, before: before, steps: steps, stats: stats };
}

/* ---------------- MP3 encoding (lamejs) ---------------- */
function toMp3(chans, kbps) {
  var enc = new lamejs.Mp3Encoder(2, SR, kbps || 256), parts = [], n = chans[0].length, B = 1152 * 20;
  var l16 = new Int16Array(B), r16 = new Int16Array(B);
  for (var o = 0; o < n; o += B) {
    var len = Math.min(B, n - o);
    for (var i = 0; i < len; i++) {
      l16[i] = Math.round(clamp(chans[0][o + i], -1, 1) * 32767);
      r16[i] = Math.round(clamp(chans[1][o + i], -1, 1) * 32767);
    }
    var buf = enc.encodeBuffer(l16.subarray(0, len), r16.subarray(0, len));
    if (buf.length) parts.push(new Uint8Array(buf));
  }
  var end = enc.flush(); if (end.length) parts.push(new Uint8Array(end));
  return parts;
}

/* loudest point in each slice, for drawing the waveform picture */
function peaks(chans, bins) {
  var n = chans[0].length, out = new Float32Array(bins), per = Math.max(1, Math.floor(n / bins));
  for (var b = 0; b < bins; b++) {
    var m = 0, e = Math.min(n, (b + 1) * per);
    for (var i = b * per; i < e; i++) { var v = Math.abs(chans[0][i]); if (v > m) m = v; }
    out[b] = m;
  }
  return out;
}

/* ---------------- worker / node glue ---------------- */
if (typeof module !== "undefined") module.exports = { findLag: findLag, debleed: debleed, run: run, lufs: lufs, toMp3: toMp3, STYLES: STYLES, TARGETS: TARGETS, SR: SR };
if (typeof importScripts === "function") {
  self.onmessage = function (e) {
    try {
      if (typeof lamejs === "undefined") importScripts(e.data.lameUrl);
      var res = run(e.data.vocal, e.data.beat, e.data.opt, function (msg, p) { self.postMessage({ type: "progress", msg: msg, p: p }); });
      self.postMessage({ type: "progress", msg: "Encoding MP3s…", p: 0.98 });
      var after = new Blob(toMp3(res.after, 256), { type: "audio/mpeg" });
      var before = new Blob(toMp3(res.before, 192), { type: "audio/mpeg" });
      self.postMessage({ type: "done", after: after, before: before, steps: res.steps, stats: res.stats,
        peaks: { after: peaks(res.after, 900), before: peaks(res.before, 900) } });
    } catch (err) {
      self.postMessage({ type: "error", msg: String(err && err.message || err) });
    }
  };
}
