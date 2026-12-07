/** The trip's place pins: A (start, green), B (destination, red), 1-5 (stops, blue);
 *  in the planner's list and on the map. */
export default function PinBadge({ text, size = 24 }: { text: string; size?: number }) {
  const color = text === "A" ? "#15803d" : text === "B" ? "#b91c1c" : "#1d4ed8";
  return (
    <span
      className="flex items-center justify-center rounded-full border-2 border-white font-bold text-white shadow"
      style={{ width: size, height: size, backgroundColor: color, fontSize: size * 0.48 }}
    >
      {text}
    </span>
  );
}
