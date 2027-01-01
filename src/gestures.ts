import { useEffect, useRef, useState } from "react";
import { Mood } from "./Mascot";

/** How long each one takes. Keep in step with `App.css`. */
const LENGTHS = { blink: 180, glance: 1700, roll: 1100, wave: 1300, hop: 620, nod: 560 };
export type Gesture = keyof typeof LENGTHS;

interface Situation {
  mood: Mood;
  open: boolean;
  /** The reply says that something was done, rather than just answering. */
  done: boolean;
  /** His eyes are following the cursor. */
  watching: boolean;
}

/** What Gideon does when the situation changes. Jokes stay out of replies, because those can be about sad things. */
function reaction(before: Situation, now: Situation): Gesture[] {
  if (now.open && !before.open && now.mood === "idle") return ["wave", "roll"];
  if (now.mood === before.mood) return [];
  if (now.mood === "reminding") return ["hop"];
  if (now.mood === "speaking" && now.done) return ["hop"];
  if (before.mood === "reminding" && now.mood === "idle") return ["nod"];
  return ["blink"];
}

/** Small things he does by himself now and then. */
function fidget({ mood, watching }: Situation): Gesture {
  const chance = Math.random();
  if (mood === "bored") return chance < 0.5 ? "roll" : "glance";
  return mood === "idle" && !watching && chance < 0.3 ? "glance" : "blink";
}

/** The gesture Gideon is making, if any. */
export function useGesture({ mood, open, done, watching }: Situation): Gesture | null {
  const [gesture, setGesture] = useState<Gesture | null>(null);
  const before = useRef<Situation>({ mood, open, done, watching });

  useEffect(() => {
    const now = { mood, open, done, watching };
    let timer: ReturnType<typeof setTimeout>;
    const play = ([next, ...rest]: Gesture[]) => {
      setGesture(next ?? null);
      timer = next
        ? setTimeout(() => play(rest), LENGTHS[next])
        : setTimeout(() => play([fidget(now)]), 2000 + Math.random() * 3000);
    };
    play(reaction(before.current, now));
    before.current = now;
    return () => clearTimeout(timer);
  }, [mood, open, done, watching]);

  return gesture;
}
