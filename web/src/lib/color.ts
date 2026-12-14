export type HSV = { h: number; s: number; v: number };
export type RGB = [number, number, number];

export function hexToRgb(hex: string): RGB {
  return [
    parseInt(hex.slice(1, 3), 16),
    parseInt(hex.slice(3, 5), 16),
    parseInt(hex.slice(5, 7), 16),
  ];
}
export function rgbToHex(rgb: RGB) {
  return "#" + rgb.map((n) => n.toString(16).padStart(2, "0")).join("");
}

/** Preserve hue on the neutral axis so moving back into the square restores it. */
export function rgbToHsv([r, g, b]: RGB, previousHue = 0): HSV {
  const max = Math.max(r, g, b);
  const d = max - Math.min(r, g, b);
  const sector = max === r ? g - b : max === g ? b - r + 2 * d : r - g + 4 * d;
  return {
    h: d ? ((sector * 60) / d + 360) % 360 : previousHue,
    s: max ? d / max : 0,
    v: max / 255,
  };
}
export function hsvToRgb({ h, s, v }: HSV): RGB {
  const channel = (offset: number) => {
    const k = (offset + h / 60) % 6;
    return Math.round(255 * v * (1 - s * Math.max(0, Math.min(k, 4 - k, 1))));
  };
  return [channel(5), channel(3), channel(1)];
}
