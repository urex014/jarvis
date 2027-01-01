import { Phase } from "./events";
import { Gesture } from "./gestures";

/** `asking` is for permission, and `bored` is for when he has waited too long for an answer. */
export type Mood = Phase | "worried" | "asking" | "reminding" | "bored";

const BODY = "#5FD7C5";
const LIMBS = "#3AB5A5";
const DARK = "#2A1610";
const MOUTH = "#7A1F2B";
/** The brand book's headphones are black, which can't be seen on the notch. */
const HEADPHONES = "#ECEFE4";

const LEFT_ARM_DOWN = "M340 599 Q283 605 283 647";
const LEFT_HAND_ON_HIP = "M340 599 Q258 622 322 672";
const RIGHT_ARM_DOWN = "M530 599 Q587 605 587 647";
const RIGHT_ARM_UP = "M530 604 Q600 600 606 540";

const ARMS: Record<Mood, [left: string, right: string]> = {
  idle: [LEFT_ARM_DOWN, RIGHT_ARM_DOWN],
  listening: [LEFT_ARM_DOWN, "M530 612 Q612 610 582 548"], // hand on the headphones
  thinking: [LEFT_ARM_DOWN, "M530 630 Q556 700 474 640"], // hand on the chin
  speaking: [LEFT_ARM_DOWN, "M530 610 Q592 634 612 590"], // moves while he talks
  worried: [LEFT_ARM_DOWN, RIGHT_ARM_DOWN],
  asking: ["M340 610 Q278 634 258 590", "M530 610 Q592 634 612 590"], // a shrug
  reminding: [LEFT_HAND_ON_HIP, "M530 599 Q612 622 548 672"], // both hands on his hips
  bored: [LEFT_HAND_ON_HIP, RIGHT_ARM_DOWN],
};

const BROWS: Partial<Record<Mood, [left: string, right: string]>> = {
  worried: ["M362 484 L398 470", "M508 484 L472 470"],
  asking: ["M364 478 L408 480", "M460 466 Q482 448 506 464"],
  reminding: ["M364 478 L408 480", "M460 466 Q482 448 506 464"],
  bored: ["M364 480 H408", "M462 480 H506"],
};

const LOOKS: Partial<Record<Mood, [x: number, y: number]>> = {
  thinking: [7, -9],
  worried: [0, 6],
  bored: [7, 5],
};

const EYES = [392, 478];

interface Props {
  mood: Mood;
  gesture: Gesture | null;
  /** How far his eyes turn, from -1 to 1 each way, or null to look ahead. */
  look: [x: number, y: number] | null;
  className: string;
}

/** Gideon, drawn after the freelancer in the Outreachly brand book. */
export default function Mascot({ mood, gesture, look, className }: Props) {
  const [leftArm, rightArm] = gesture === "wave" ? [LEFT_ARM_DOWN, RIGHT_ARM_UP] : ARMS[mood];
  return (
    <svg viewBox="255 385 372 402" className={`overflow-visible ${className}`} aria-hidden="true">
      <g className={`mascot mascot-${mood} ${gesture ? `gesture-${gesture}` : ""}`} strokeLinecap="round" fill="none">
        <g stroke={LIMBS} strokeWidth={43}>
          <path d="M385 710 L382 760" />
          <path d="M485 710 L488 760" className="mascot-foot" />
        </g>
        <g className="mascot-body" style={look ? { rotate: `${look[0] * 5}deg` } : undefined}>
          <path d="M318.5 531 a116.5 117 0 0 1 233 0 V622 a116.5 117 0 0 1 -233 0 Z" fill={BODY} />
          <g fill="#FF8F7A" opacity={0.55}>
            <ellipse cx={353} cy={572} rx={20} ry={14} />
            <ellipse cx={517} cy={572} rx={20} ry={14} />
          </g>
          <path d="M316 523 A119 119 0 0 1 554 523" stroke={HEADPHONES} strokeWidth={23} />
          <g fill={HEADPHONES}>
            <rect x={295} y={487} width={46} height={87} rx={20} />
            <rect x={529} y={487} width={46} height={87} rx={20} />
          </g>
          <Eyes look={look ? [look[0] * 15, look[1] * 15] : (LOOKS[mood] ?? [0, 0])} brows={BROWS[mood]} />
          <Mouth mood={mood} />
          <g stroke={LIMBS} strokeWidth={43} className="mascot-arms">
            <path d={leftArm} className="mascot-arm" />
            <path d={rightArm} className="mascot-arm mascot-right-arm" />
          </g>
        </g>
      </g>
    </svg>
  );
}

function Eyes({ look: [x, y], brows }: { look: [number, number]; brows?: [string, string] }) {
  return (
    <>
      <g className="mascot-eyes">
        {EYES.map((cx) => (
          <g key={cx} clipPath={`url(#eye-${cx})`}>
            <clipPath id={`eye-${cx}`}>
              <ellipse cx={cx} cy={524} rx={33} ry={37} />
            </clipPath>
            <ellipse cx={cx} cy={524} rx={33} ry={37} fill="#fff" />
            <g className="mascot-look" style={{ transform: `translate(${x}px, ${y}px)` }}>
              <g className="mascot-pupil">
                <ellipse cx={cx} cy={524} rx={22} ry={26} fill={DARK} />
                <circle cx={cx - 7} cy={514} r={8} fill="#fff" />
              </g>
            </g>
            <path d={`M${cx - 40} 480 H${cx + 40} V518 H${cx - 40} Z`} fill={LIMBS} className="mascot-lid" />
          </g>
        ))}
      </g>
      {brows && (
        <g stroke={DARK} strokeWidth={10}>
          {brows.map((d) => (
            <path key={d} d={d} />
          ))}
        </g>
      )}
    </>
  );
}

function Mouth({ mood }: { mood: Mood }) {
  switch (mood) {
    case "listening":
      return <path d="M413 586 Q435 606 457 586" stroke={DARK} strokeWidth={11} />;
    case "idle":
      return <path d="M415 588 Q435 602 455 588" stroke={DARK} strokeWidth={11} />;
    case "thinking":
      return <path d="M418 594 H448" stroke={DARK} strokeWidth={11} />;
    case "asking":
    case "reminding":
      return <path d="M413 594 Q440 604 459 582" stroke={DARK} strokeWidth={11} />;
    case "bored":
      return <path d="M418 598 L454 592" stroke={DARK} strokeWidth={11} />;
    case "worried":
      return <path d="M413 602 Q435 582 457 602" stroke={DARK} strokeWidth={11} />;
    default:
      return (
        <path
          d="M399 580 Q435 590 470 580 Q466 628 435 628 Q404 628 399 580 Z"
          fill={MOUTH}
          className="mascot-mouth"
        />
      );
  }
}
