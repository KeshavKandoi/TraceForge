"use client";

import { Activity, ArrowRight } from "lucide-react";
import { useState } from "react";

const spans = [
  { operation: "POST /checkout", service: "gateway", start: 0, duration: 248, color: "emerald" },
  { operation: "create_order", service: "orders", start: 24, duration: 196, color: "cobalt" },
  { operation: "INSERT orders", service: "postgres", start: 84, duration: 116, color: "indigo" },
  { operation: "publish order.created", service: "worker", start: 204, duration: 36, color: "coral" },
];

export default function TracePreview() {
  const [selected, setSelected] = useState(0);
  const span = spans[selected];

  return (
    <figure className="trace-preview">
      <figcaption className="preview-heading">
        <div>
          <span className="preview-tag">
            <Activity size={13} /> Sample trace
          </span>
          <strong>Checkout request</strong>
        </div>
        <span className="preview-total">248 ms total</span>
      </figcaption>
      <div className="preview-ruler" aria-hidden="true">
        <span>0 ms</span>
        <span>125 ms</span>
        <span>250 ms</span>
      </div>
      <div className="preview-spans" aria-label="Sample checkout spans">
        {spans.map((item, index) => (
          <button
            key={item.operation}
            type="button"
            aria-pressed={index === selected}
            onClick={() => setSelected(index)}
            className="preview-span"
          >
            <span>
              <strong>{item.operation}</strong>
              <small>{item.service}</small>
            </span>
            <span className="preview-track" aria-hidden="true">
              <span
                className={`preview-bar ${item.color}`}
                style={{ left: `${item.start / 2.5}%`, width: `${item.duration / 2.5}%` }}
              />
            </span>
          </button>
        ))}
      </div>
      <div className="preview-detail" aria-live="polite">
        <span>
          {span.service}
          <ArrowRight size={13} />
          <strong>{span.operation}</strong>
        </span>
        <strong>{span.duration} ms · +{span.start} ms</strong>
      </div>
    </figure>
  );
}
