// Animated particle flow: particles drift with the wind field and fade out, showing where
// the air (and its pollution) is carried. Time is sped up: 1 m/s moves a particle
// DEG_PER_MS degrees per second of animation (~11 km per second, SPEEDUP x real time).
import { useEffect, useRef, useState } from "react";

export const COUNT = 1400;
export const DEG_PER_MS = 0.1; // degrees per second per m/s
export const SPEEDUP = Math.round((DEG_PER_MS * 111_000) / 1000) * 1000; // ~11,000
const LIFE_S: [number, number] = [4, 10];
const TRAIL = 5; // frames between a particle's tail and head
const FPS = 30;

export interface Streak {
  from: [number, number, number];
  to: [number, number, number];
  alpha: number;
}

interface State {
  lon: Float64Array;
  lat: Float64Array;
  age: Float64Array;
  life: Float64Array;
  hist: Float64Array; // TRAIL past positions (lon, lat) per particle, ring buffer
}

/**
 * Particles over the wind field: `wind(lon, lat)` gives u, v in m/s (null outside the
 * field, where particles respawn); `spawn()` a random start point; `height(lon, lat)` the
 * z in metres (3D view: on top of the columns). Returns the current streaks.
 */
export function useParticles(
  enabled: boolean,
  wind: ((lon: number, lat: number) => [number, number] | null) | null,
  spawn: (() => [number, number]) | null,
  height: (lon: number, lat: number) => number,
): Streak[] {
  const [streaks, setStreaks] = useState<Streak[]>([]);
  const state = useRef<State | null>(null);
  const live = useRef({ wind, spawn, height });
  live.current = { wind, spawn, height };

  useEffect(() => {
    if (!enabled || !wind || !spawn) {
      setStreaks([]);
      return;
    }
    const reset = (s: State, i: number, randomAge: boolean) => {
      const [lo, la] = live.current.spawn!();
      s.lon[i] = lo;
      s.lat[i] = la;
      s.life[i] = LIFE_S[0] + Math.random() * (LIFE_S[1] - LIFE_S[0]);
      s.age[i] = randomAge ? Math.random() * s.life[i] : 0;
      for (let k = 0; k < TRAIL; k++) {
        s.hist[(i * TRAIL + k) * 2] = lo;
        s.hist[(i * TRAIL + k) * 2 + 1] = la;
      }
    };
    if (!state.current) {
      const s: State = {
        lon: new Float64Array(COUNT), lat: new Float64Array(COUNT), age: new Float64Array(COUNT),
        life: new Float64Array(COUNT), hist: new Float64Array(COUNT * TRAIL * 2),
      };
      for (let i = 0; i < COUNT; i++) reset(s, i, true);
      state.current = s;
    }
    let frame = 0;
    let last = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (now - last < 1000 / FPS - 2) return;
      const dt = Math.min((now - last) / 1000, 0.1);
      last = now;
      frame++;
      const s = state.current!;
      const { wind: w, height: h } = live.current;
      const out: Streak[] = [];
      const slot = frame % TRAIL;
      for (let i = 0; i < COUNT; i++) {
        s.age[i] += dt;
        const uv = w!(s.lon[i], s.lat[i]);
        if (!uv || s.age[i] > s.life[i]) {
          reset(s, i, false);
          continue;
        }
        const cos = Math.cos((s.lat[i] * Math.PI) / 180);
        s.lon[i] += (uv[0] * DEG_PER_MS * dt) / cos;
        s.lat[i] += uv[1] * DEG_PER_MS * dt;
        const tailLon = s.hist[(i * TRAIL + slot) * 2];
        const tailLat = s.hist[(i * TRAIL + slot) * 2 + 1];
        s.hist[(i * TRAIL + slot) * 2] = s.lon[i];
        s.hist[(i * TRAIL + slot) * 2 + 1] = s.lat[i];
        // Fade in over the first second, out over the last third of the life.
        const t = s.age[i] / s.life[i];
        const alpha = Math.min(1, s.age[i]) * Math.min(1, (1 - t) * 3);
        out.push({
          from: [tailLon, tailLat, h(tailLon, tailLat)],
          to: [s.lon[i], s.lat[i], h(s.lon[i], s.lat[i])],
          alpha,
        });
      }
      setStreaks(out);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [enabled, wind, spawn]);

  return streaks;
}
