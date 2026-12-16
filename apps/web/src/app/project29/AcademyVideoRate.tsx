"use client";

import { academySpeeds, supportedSpeed } from "@/lib/academy-media-clock";

export function AcademyVideoRate({value, onChange, disabled = false}: {
  value: number;
  onChange: (rate: number) => void;
  disabled?: boolean;
}) {
  return <label className="academy-video-rate">倍速
    <select aria-label="播放倍速" disabled={disabled} value={value} onChange={event => {
      const rate = Number(event.target.value);
      if (supportedSpeed(rate)) onChange(rate);
    }}>
      {academySpeeds.map(rate => <option key={rate} value={rate}>{rate}×</option>)}
    </select>
  </label>;
}
