"use client";

export default function Mark({ size = 28 }: { size?: number }) {
  return (
    <div className="mark">
      <div
        className="mark-glyph"
        style={{ width: size, height: size, fontSize: Math.round(size * 0.7), borderRadius: Math.round(size * 0.28) }}
      >
        <span>A</span>
      </div>
      <div className="mark-name">
        academic<em>·OS</em>
      </div>
    </div>
  );
}
