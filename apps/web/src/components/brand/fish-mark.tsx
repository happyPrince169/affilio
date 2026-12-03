/**
 * The AFFI mark: a red fish on a white tile. The family shares the fish; each product has its
 * own sign on the body: AFFILIO a plain gill line, AffiScout a magnifying glass, the Reup
 * extension a play triangle. Each repository keeps its own copy of its drawing.
 */
export function FishMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" aria-hidden className={className}>
      <rect width="64" height="64" rx="14" fill="#fff" />
      <g transform="translate(5.8 5.8) scale(.82)">
        <path
          fill="#e11d2e"
          d="M60 32C52 16 31 12 19 25L5 14c2.6 6.4 3.6 12 3.6 18S7.6 43.6 5 50l14-11c12 13 33 9 41-7Z"
        />
        <path fill="#e11d2e" d="M27 19c3-7.5 11-9.5 17-6.5l-4 6.5Z" />
        <path
          fill="none"
          stroke="#fff"
          strokeWidth="2.6"
          strokeLinecap="round"
          d="M40 22.5c-3.2 6-3.2 13 0 19"
        />
        <circle cx="50.5" cy="28" r="3.2" fill="#fff" />
        <circle cx="51.2" cy="28" r="1.4" fill="#7f0d18" />
      </g>
    </svg>
  );
}
