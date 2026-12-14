/**
 * Render a 16x8 relative-load pressure grid onto a Canvas (for 3D mattress texture or 2D record replay).
 * Matches the YlOrRd (0.0 pale yellow -> 1.0 deep crimson) palette + dashed sacrum ROI + '+' centroid.
 */
export function heatColor(v) {
  const t = Math.max(0, Math.min(1, v));
  if (t < 0.25) {
    const k = t / 0.25;
    return `rgb(${Math.round(255 - 1 * k)}, ${Math.round(255 - 18 * k)}, ${Math.round(204 - 44 * k)})`;
  } else if (t < 0.55) {
    const k = (t - 0.25) / 0.3;
    return `rgb(${Math.round(254 - 1 * k)}, ${Math.round(237 - 96 * k)}, ${Math.round(160 - 100 * k)})`;
  } else if (t < 0.8) {
    const k = (t - 0.55) / 0.25;
    return `rgb(${Math.round(253 - 26 * k)}, ${Math.round(141 - 115 * k)}, ${Math.round(60 - 32 * k)})`;
  } else {
    const k = (t - 0.8) / 0.2;
    return `rgb(${Math.round(227 - 99 * k)}, ${Math.round(26 - 26 * k)}, ${Math.round(28 + 10 * k)})`;
  }
}

export function drawPressureGrid(canvas, grid16x8, centroidX = 0.5, centroidY = 0.5) {
  if (!canvas || !grid16x8 || grid16x8.length !== 16) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width;
  const H = canvas.height;
  const cw = W / 8;
  const ch = H / 16;

  ctx.clearRect(0, 0, W, H);
  for (let r = 0; r < 16; r++) {
    for (let c = 0; c < 8; c++) {
      ctx.fillStyle = heatColor(grid16x8[r][c] ?? 0);
      ctx.fillRect(c * cw, r * ch, cw, ch);
      ctx.strokeStyle = 'rgba(255,255,255,0.55)';
      ctx.lineWidth = 1;
      ctx.strokeRect(c * cw, r * ch, cw, ch);
    }
  }

  // Dashed Sacrum ROI box (rows 6..9, cols 2..4 -> cols 2..5, rows 6..10)
  ctx.save();
  ctx.setLineDash([6, 4]);
  ctx.strokeStyle = '#0f2942';
  ctx.lineWidth = 2.5;
  ctx.strokeRect(2 * cw, 6 * ch, 3 * cw, 4 * ch);
  ctx.restore();

  // '+' Centroid marker
  const px = centroidX * W;
  const py = centroidY * H;
  ctx.save();
  ctx.strokeStyle = '#002060';
  ctx.lineWidth = 3.5;
  ctx.beginPath();
  ctx.moveTo(px - 10, py);
  ctx.lineTo(px + 10, py);
  ctx.moveTo(px, py - 10);
  ctx.lineTo(px, py + 10);
  ctx.stroke();
  ctx.restore();
}
