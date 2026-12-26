import { FormEvent, useEffect, useRef, useState } from "react";
import { PreviewData, ToolTrace } from "../api";

export interface ChatEntry {
  id: string;
  role: "user" | "assistant" | "status";
  text: string;
  tools?: ToolTrace[];
  preview?: PreviewData | null;
}

const STARTER_PROMPTS = [
  "Order something spicy under ₹300 that arrives in 30 minutes",
  "Show vegetarian restaurants near me",
  "Recommend popular biryani under ₹350",
];

interface FloatingGenieProps {
  open: boolean;
  onToggle: (next: boolean) => void;
  messages: ChatEntry[];
  input: string;
  onInputChange: (val: string) => void;
  sending: boolean;
  onSend: (text: string) => void;
  payMethod: "UPI" | "CARD" | "WALLET" | "COD";
  onPayMethodChange: (m: "UPI" | "CARD" | "WALLET" | "COD") => void;
  ackBudget: boolean;
  onAckBudgetChange: (v: boolean) => void;
  ackHighValue: boolean;
  onAckHighValueChange: (v: boolean) => void;
  onConfirmPreview: (preview: PreviewData) => void;
  onApplySearch?: (q: string) => void;
}

export function FloatingGenie({
  open,
  onToggle,
  messages,
  input,
  onInputChange,
  sending,
  onSend,
  payMethod,
  onPayMethodChange,
  ackBudget,
  onAckBudgetChange,
  ackHighValue,
  onAckHighValueChange,
  onConfirmPreview,
  onApplySearch,
}: FloatingGenieProps) {
  const [minimized, setMinimized] = useState(false);
  const feedEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open && !minimized) {
      feedEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, open, minimized]);

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    onSend(input);
  }

  return (
    <>
      {!open && (
        <button
          type="button"
          className="genie-fab"
          aria-label="Open Genie AI food assistant"
          onClick={() => {
            setMinimized(false);
            onToggle(true);
          }}
        >
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3z" />
            <path d="M19 16l.9 2.1L22 19l-2.1.9L19 22l-.9-2.1L16 19l2.1-.9L19 16z" />
          </svg>
        </button>
      )}

      {open && (
        <aside
          className={`genie-drawer ${minimized ? "minimized" : ""}`}
          role="dialog"
          aria-label="Genie AI assistant"
        >
          <header className="genie-drawer-head">
            <div className="genie-drawer-title">
              <span className="genie-dot" aria-hidden="true" />
              <strong>Genie AI</strong>
              <span className="muted">Same live menu &amp; safety rules</span>
            </div>
            <div className="genie-drawer-actions">
              <button
                type="button"
                className="genie-icon-btn"
                aria-label={minimized ? "Expand Genie AI" : "Minimize Genie AI"}
                onClick={() => setMinimized((m) => !m)}
              >
                {minimized ? "+" : "−"}
              </button>
              <button
                type="button"
                className="genie-icon-btn"
                aria-label="Close Genie AI"
                onClick={() => onToggle(false)}
              >
                ×
              </button>
            </div>
          </header>

          {!minimized && (
            <>
              <div className="genie-feed" role="log" aria-live="polite">
                {messages.length === 0 && (
                  <div className="genie-empty">
                    <p className="muted">
                      Ask Genie to find dishes, filter by budget/ETA, or build a preview while you browse.
                    </p>
                    <div className="genie-starters">
                      {STARTER_PROMPTS.map((p) => (
                        <button key={p} type="button" className="genie-starter" onClick={() => onSend(p)}>
                          {p}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {messages.map((m) => (
                  <div key={m.id} className={`msg ${m.role}`}>
                    {m.role === "status" && <span className="status-dot" aria-hidden="true" />}
                    <span>{m.text}</span>
                    {m.tools && m.tools.length > 0 && (
                      <details className="tool-trace">
                        <summary>{m.tools.length} tool call{m.tools.length > 1 ? "s" : ""}</summary>
                        {m.tools.map((t, i) => (
                          <pre key={i}>
                            <span className={t.status === "ok" ? "status-ok" : "status-blocked"}>[{t.status}]</span>{" "}
                            {t.name}({JSON.stringify(t.arguments)}) · {t.latency_ms}ms
                            {t.error_code ? ` · ${t.error_code}` : ""}
                          </pre>
                        ))}
                      </details>
                    )}
                    {m.role === "assistant" && onApplySearch && m.tools?.some((t) => t.name === "search_restaurants") && (
                      <button
                        type="button"
                        className="genie-sync-btn"
                        onClick={() => {
                          const call = m.tools?.find((t) => t.name === "search_restaurants");
                          const q = String(call?.arguments?.query || call?.arguments?.cuisine || "");
                          if (q) onApplySearch(q);
                        }}
                      >
                        Show matching in browse
                      </button>
                    )}
                    {m.preview && (
                      <div className="preview-card" role="region" aria-label="Order preview">
                        <h4>Review order · {m.preview.restaurant_name}</h4>
                        {m.preview.items.map((it) => (
                          <div key={it.dish_id} className="preview-item tabular">
                            <span>{it.quantity}× {it.name}</span>
                            <span>₹{it.line_total}</span>
                          </div>
                        ))}
                        {m.preview.bill_breakdown ? (
                          <div className="bill-mini">
                            <div className="bill-mini-row"><span>Item total</span><span>₹{m.preview.bill_breakdown.item_total_rs}</span></div>
                            <div className="bill-mini-row"><span>Packaging</span><span>₹{m.preview.bill_breakdown.packaging_fee_rs}</span></div>
                            <div className="bill-mini-row">
                              <span>Delivery</span>
                              <span>{m.preview.bill_breakdown.free_delivery_applied ? "Free" : `₹${m.preview.bill_breakdown.delivery_fee_rs}`}</span>
                            </div>
                            <div className="bill-mini-row"><span>Platform fee</span><span>₹{m.preview.bill_breakdown.platform_fee_rs}</span></div>
                            <div className="bill-mini-row"><span>GST</span><span>₹{m.preview.bill_breakdown.gst_total_rs.toFixed(2)}</span></div>
                            <div className="bill-mini-total"><span>To pay</span><span>₹{m.preview.bill_breakdown.grand_total_rs.toFixed(2)}</span></div>
                          </div>
                        ) : (
                          <div className="total-line"><span>Total</span><span>₹{m.preview.total}</span></div>
                        )}
                        <div className="field" style={{ marginTop: 8, marginBottom: 4 }}>
                          <label htmlFor={`gpay-${m.preview.confirmation_id}`}>Payment method</label>
                          <select
                            id={`gpay-${m.preview.confirmation_id}`}
                            value={payMethod}
                            onChange={(e) => onPayMethodChange(e.target.value as "UPI" | "CARD" | "WALLET" | "COD")}
                          >
                            <option value="UPI">UPI</option>
                            <option value="CARD">Card</option>
                            <option value="WALLET">Wallet</option>
                            <option value="COD">Cash on Delivery</option>
                          </select>
                        </div>
                        {m.preview.requires_budget_ack && (
                          <label className="ack-row">
                            <input type="checkbox" checked={ackBudget} onChange={(e) => onAckBudgetChange(e.target.checked)} />
                            Confirm over-budget order
                          </label>
                        )}
                        {m.preview.requires_high_value_ack && (
                          <label className="ack-row">
                            <input type="checkbox" checked={ackHighValue} onChange={(e) => onAckHighValueChange(e.target.checked)} />
                            Confirm high-value order (&gt;₹2,000)
                          </label>
                        )}
                        <div className="preview-actions">
                          <button type="button" className="primary" onClick={() => onConfirmPreview(m.preview!)}>
                            Place order
                          </button>
                          <button type="button" onClick={() => onSend("cancel")}>Cancel</button>
                        </div>
                      </div>
                    )}
                  </div>
                ))}
                <div ref={feedEndRef} />
              </div>

              <form className="genie-input-bar" onSubmit={handleSubmit}>
                <label htmlFor="genie-chat-input" className="sr-only">Ask Genie</label>
                <input
                  id="genie-chat-input"
                  value={input}
                  onChange={(e) => onInputChange(e.target.value)}
                  placeholder="Ask Genie (e.g. spicy veg under ₹300)"
                  disabled={sending}
                />
                <button type="submit" className="primary" disabled={sending || !input.trim()}>
                  {sending ? "…" : "Send"}
                </button>
              </form>
            </>
          )}
        </aside>
      )}
    </>
  );
}
