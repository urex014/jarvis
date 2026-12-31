import { Phase } from "./events";

export type Mood = Phase | "worried";

const BODY = "#5FD7C5";
const LIMBS = "#3AB5A5";
const DARK = "#2A1610";
const MOUTH = "#7A1F2B";
/** The brand book's headphones are black, which can't be seen on the notch. */
const HEADPHONES = "#ECEFE4";

const RIGHT_ARM_DOWN = "M530 599 Q587 605 587 647";
const RIGHT_ARMS: Record<Mood, string> = {
  idle: RIGHT_ARM_DOWN,
  listening: "M530 612 Q612 610 582 548", // hand on the headphones
  thinking: "M530 630 Q556 700 474 640", // hand on the chin
  speaking: "M530 604 Q600 600 606 540", // waving
  worried: RIGHT_ARM_DOWN,
};

/** Gideon, drawn after the freelancer in the Outreachly brand book. */
export default function Mascot({ mood, headOnly, className }: { mood: Mood; headOnly?: boolean; className: string }) {
  return (
    <svg viewBox={headOnly ? "285 385 300 262" : "255 385 372 402"} className={`overflow-visible ${className}`} aria-hidden="true">
      <g className={`mascot mascot-${mood}`} strokeLinecap="round" fill="none">
        <g stroke={LIMBS} strokeWidth={43}>
          <path d="M385 710 L382 760" />
          <path d="M485 710 L488 760" />
        </g>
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
        <Eyes mood={mood} />
        <Mouth mood={mood} />
        {!headOnly && (
          <g stroke={LIMBS} strokeWidth={43}>
            <path d="M340 599 Q283 605 283 647" />
            <path d={RIGHT_ARMS[mood]} className="mascot-arm" />
          </g>
        )}
      </g>
    </svg>
  );
}

function Eyes({ mood }: { mood: Mood }) {
  if (mood === "idle") {
    return (
      <g stroke={DARK} strokeWidth={13}>
        <path d="M360 531 Q387 484 414 531" />
        <path d="M456 531 Q483 484 510 531" />
      </g>
    );
  }
  // Looking up while thinking, and down when something's wrong.
  const [dx, dy] = mood === "thinking" ? [7, -9] : mood === "worried" ? [0, 6] : [0, 0];
  return (
    <>
      <g className="mascot-eyes">
        {[392, 478].map((x) => (
          <g key={x}>
            <ellipse cx={x} cy={524} rx={33} ry={37} fill="#fff" />
            <ellipse cx={x + dx} cy={524 + dy} rx={22} ry={26} fill={DARK} />
            <circle cx={x + dx - 7} cy={514 + dy} r={8} fill="#fff" />
          </g>
        ))}
      </g>
      {mood === "worried" && (
        <g stroke={DARK} strokeWidth={10}>
          <path d="M362 484 L398 470" />
          <path d="M508 484 L472 470" />
        </g>
      )}
    </>
  );
}

function Mouth({ mood }: { mood: Mood }) {
  switch (mood) {
    case "listening":
      return <path d="M413 586 Q435 606 457 586" stroke={DARK} strokeWidth={11} />;
    case "thinking":
      return <path d="M418 594 H448" stroke={DARK} strokeWidth={11} />;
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
