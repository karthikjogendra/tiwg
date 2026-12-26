import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  CartUpsellData,
  CartView,
  Diet,
  FeedPick,
  MenuView,
  OrderData,
  PersonalizedFeed,
  PreviewData,
  Profile,
  RestaurantSummary,
  streamSSE,
  ToolTrace,
} from "./api";
import { buildPosterSlides, FeaturedCarousel } from "./components/FeaturedCarousel";
import { ChatEntry, FloatingGenie } from "./components/FloatingGenie";
import { formatAllergenList, getDishImage, getRestaurantCover } from "./utils/foodImages";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const CUISINES = ["", "Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food"];
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];
const ORDER_STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

const DIET_LABELS: Record<Diet, string> = {
  veg: "Veg",
  jain: "Jain",
  eggetarian: "Eggetarian",
  nonveg: "Non-veg",
};

function cuisineSlug(cuisine: string): string {
  const s = cuisine.toLowerCase().replace(/\s+/g, "-");
  return [
    "biryani",
    "south-indian",
    "north-indian",
    "desserts",
    "chinese",
    "street-food",
    "healthy",
    "seafood",
  ].includes(s)
    ? `cuisine-${s}`
    : "cuisine-default";
}

function FssaiMark({ vegType }: { vegType: string }) {
  const cls = vegType === "nonveg" ? "nonveg" : vegType === "egg" ? "egg" : "veg";
  const label = vegType === "nonveg" ? "Non-veg" : vegType === "egg" ? "Egg" : "Veg";
  return (
    <span className={`fssai ${cls}`} title={label} aria-label={label}>
      {cls === "nonveg" ? <span className="fssai-tri" /> : <span className="fssai-dot" />}
    </span>
  );
}

function LocationPin() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
      <path d="M8 14s5-4.4 5-8a5 5 0 1 0-10 0c0 3.6 5 8 5 8Z" />
      <circle cx="8" cy="6" r="1.6" />
    </svg>
  );
}

function SearchIcon() {
  return (
    <svg className="search-icon" width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
      <circle cx="7" cy="7" r="4.8" />
      <path d="m10.8 10.8 3.2 3.2" strokeLinecap="round" />
    </svg>
  );
}

function FilterIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden="true">
      <path d="M2 4h12M4.5 8h7M6.5 12h3" />
    </svg>
  );
}

function formatOpenLabel(hours: string): string {
  if (hours === "18:00-02:00") return "Open till 2 am";
  if (hours === "10:00-23:00") return "Open till 11 pm";
  return hours;
}

function BrandMark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
        <path d="M2 10.5h12" />
        <path d="M3.5 10.5a4.5 4.5 0 0 1 9 0" />
        <path d="M8 4v2" />
      </svg>
    </span>
  );
}

export default function App() {
  const [authChecked, setAuthChecked] = useState(false);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [cart, setCart] = useState<CartView | null>(null);
  const [orders, setOrders] = useState<OrderData[]>([]);
  const [showProfile, setShowProfile] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [showAccountMenu, setShowAccountMenu] = useState(false);
  const [genieOpen, setGenieOpen] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartPreview, setCartPreview] = useState<PreviewData | null>(null);
  const [showSuggestions, setShowSuggestions] = useState(false);

  const [authMode, setAuthMode] = useState<"login" | "signup" | "otp">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [otpIdentifier, setOtpIdentifier] = useState("");
  const [otpChallengeId, setOtpChallengeId] = useState<string | null>(null);
  const [otpCode, setOtpCode] = useState("");
  const [devOtpHint, setDevOtpHint] = useState<string | null>(null);
  const [payMethod, setPayMethod] = useState<"UPI" | "CARD" | "WALLET" | "COD">("UPI");
  const [city, setCity] = useState("Bengaluru");
  const [address, setAddress] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState<string>("500");

  // Chat state
  const [convId, setConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatEntry[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ackBudget, setAckBudget] = useState(false);
  const [ackHighValue, setAckHighValue] = useState(false);

  // Browse state
  const [bQuery, setBQuery] = useState("");
  const [bCuisine, setBCuisine] = useState("");
  const [bSort, setBSort] = useState<"rating" | "eta" | "price">("rating");
  const [bFastOnly, setBFastOnly] = useState(false);
  const [bTopRated, setBTopRated] = useState(false);
  const [bUnder200, setBUnder200] = useState(false);
  const [bSpiceMode, setBSpiceMode] = useState<"any" | "mild" | "spicy">("any");
  const [restaurants, setRestaurants] = useState<RestaurantSummary[]>([]);
  const [allDishes, setAllDishes] = useState<FeedPick[]>([]);
  const [selectedMenu, setSelectedMenu] = useState<MenuView | null>(null);
  const [browseLoading, setBrowseLoading] = useState(false);
  const [feed, setFeed] = useState<PersonalizedFeed | null>(null);
  const [upsells, setUpsells] = useState<CartUpsellData | null>(null);
  const [pendingSwitch, setPendingSwitch] = useState<{ dishId: string; label: string } | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [queuedCarts, setQueuedCarts] = useState<
    Record<
      string,
      {
        restaurant_id: string;
        restaurant_name: string;
        items: { dish_id: string; name: string; unit_price: number; quantity: number }[];
      }
    >
  >({});
  const cartQueueRef = useRef<Promise<unknown>>(Promise.resolve());

  function applyProfile(p: Profile) {
    setProfile(p);
    setCity(p.city);
    setAddress(p.address);
    setDiet(p.diet);
    setAllergens(p.allergens);
    setBudget(p.default_budget ? String(p.default_budget) : "");
  }

  async function refreshSide() {
    const [c, o] = await Promise.all([api.getCart(), api.listOrders()]);
    setCart(c);
    setOrders(o.orders);
  }

  useEffect(() => {
    Promise.all([api.getProfile(), api.getCart(), api.listOrders()])
      .then(([p, c, o]) => {
        applyProfile(p);
        setCart(c);
        setOrders(o.orders);
      })
      .catch(() => {
        setProfile(null);
      })
      .finally(() => setAuthChecked(true));
  }, []);

  useEffect(() => {
    if (profile && restaurants.length === 0 && !selectedMenu) {
      loadRestaurants();
    }
    if (profile && !feed) {
      api.getRecommendationsFeed().then(setFeed).catch(() => setFeed(null));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile]);

  useEffect(() => {
    if (profile && cart && cart.items.length > 0) {
      api.getCartUpsells().then(setUpsells).catch(() => setUpsells(null));
    } else {
      setUpsells(null);
      setCartPreview(null);
    }
  }, [profile, cart]);

  function toggleAllergen(item: string) {
    setAllergens((prev) => (prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item]));
  }

  async function loadRestaurants(overrides?: {
    q?: string;
    cuisine?: string;
    fast?: boolean;
    topRated?: boolean;
    under200?: boolean;
    spice?: "any" | "mild" | "spicy";
  }) {
    const qVal = overrides?.q !== undefined ? overrides.q : bQuery;
    const cuisineVal = overrides?.cuisine !== undefined ? overrides.cuisine : bCuisine;
    const fastVal = overrides?.fast !== undefined ? overrides.fast : bFastOnly;
    const topVal = overrides?.topRated !== undefined ? overrides.topRated : bTopRated;
    const underVal = overrides?.under200 !== undefined ? overrides.under200 : bUnder200;
    const spiceVal = overrides?.spice !== undefined ? overrides.spice : bSpiceMode;
    setError(null);
    setBrowseLoading(true);
    try {
      const filterParams = {
        q: qVal,
        cuisine: cuisineVal,
        max_price: underVal ? "200" : "",
        min_rating: topVal ? "4.0" : "",
        max_eta: fastVal ? "25" : "",
        min_spice: spiceVal === "spicy" ? "3" : "",
        max_spice: spiceVal === "mild" ? "2" : "",
      };
      const [res, dishRes] = await Promise.all([
        api.searchRestaurants(filterParams),
        api.searchDishes({ ...filterParams, limit: 180 }),
      ]);
      setRestaurants(res.restaurants);
      setAllDishes(dishRes.dishes);
      setSelectedMenu(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBrowseLoading(false);
    }
  }

  function clearAllFilters() {
    setBQuery("");
    setBCuisine("");
    setBFastOnly(false);
    setBTopRated(false);
    setBUnder200(false);
    setBSpiceMode("any");
    loadRestaurants({ q: "", cuisine: "", fast: false, topRated: false, under200: false, spice: "any" });
  }

  // Debounced live search when typing in navbar
  useEffect(() => {
    if (!profile || selectedMenu) return;
    const t = window.setTimeout(() => {
      loadRestaurants({ q: bQuery });
    }, 300);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bQuery]);

  const activeFilterCount = [bCuisine, bFastOnly, bTopRated, bUnder200, bSpiceMode !== "any"].filter(Boolean).length;
  const searchSuggestions = useMemo(() => {
    const q = bQuery.trim().toLowerCase();
    if (!q) return [];
    const out: { label: string; kind: string; query: string }[] = [];
    for (const c of CUISINES) {
      if (c && c.toLowerCase().includes(q)) out.push({ label: c, kind: "Cuisine", query: c });
    }
    for (const r of restaurants) {
      if (r.name.toLowerCase().includes(q)) out.push({ label: r.name, kind: r.cuisine, query: r.name });
    }
    return out.slice(0, 6);
  }, [bQuery, restaurants]);

  const posterSlides = useMemo(
    () => buildPosterSlides(feed?.popular_picks || [], feed?.time_slot_label || "Most ordered near you"),
    [feed]
  );

  async function openMenu(restId: string) {
    setError(null);
    setBrowseLoading(true);
    try {
      const m = await api.getMenu(restId);
      setSelectedMenu(m);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBrowseLoading(false);
    }
  }

  function enqueueCart<T>(op: () => Promise<T>): Promise<T> {
    const next = cartQueueRef.current.then(op, op);
    cartQueueRef.current = next.catch(() => {});
    return next;
  }

  function findInAllCarts(dishId: string): { inActive: boolean; restaurantId?: string; quantity: number } | undefined {
    const active = cart?.items.find((it) => it.dish_id === dishId);
    if (active) return { inActive: true, restaurantId: cart?.restaurant_id ?? undefined, quantity: active.quantity };
    for (const qc of Object.values(queuedCarts)) {
      const hit = qc.items.find((it) => it.dish_id === dishId);
      if (hit) return { inActive: false, restaurantId: qc.restaurant_id, quantity: hit.quantity };
    }
    return undefined;
  }

  function snapshotActiveCart(c: CartView | null) {
    if (!c || !c.restaurant_id || c.items.length === 0) return;
    const dishes = c.items.filter((it) => it.item_type !== "addon");
    if (dishes.length === 0) return;
    setQueuedCarts((prev) => ({
      ...prev,
      [c.restaurant_id!]: {
        restaurant_id: c.restaurant_id!,
        restaurant_name: c.restaurant_name || "Previous restaurant",
        items: dishes.map((it) => ({
          dish_id: it.dish_id,
          name: it.name,
          unit_price: it.unit_price,
          quantity: it.quantity,
        })),
      },
    }));
  }

  async function handleAddDish(dishId: string, _label = "this dish") {
    setError(null);
    setPendingSwitch(null);
    try {
      const updated = await enqueueCart(() => api.addToCart(dishId, 1, false));
      setCart(updated);
    } catch (err) {
      const msg = (err as Error).message;
      if (msg.includes("replace_cart=true")) {
        try {
          snapshotActiveCart(cart);
          let updated = await enqueueCart(() => api.addToCart(dishId, 1, true));
          const rid = updated.restaurant_id;
          if (rid && queuedCarts[rid]) {
            const extras = queuedCarts[rid].items.filter((it) => it.dish_id !== dishId);
            setQueuedCarts((prev) => {
              const copy = { ...prev };
              delete copy[rid];
              return copy;
            });
            for (const ex of extras) {
              updated = await enqueueCart(() => api.addToCart(ex.dish_id, ex.quantity, false));
            }
          }
          setCart(updated);
        } catch (e2) {
          setError((e2 as Error).message);
        }
      } else {
        setError(msg);
      }
    }
  }

  function handleStepDish(dishId: string, delta: number, currentQty: number) {
    setError(null);
    const hit = findInAllCarts(dishId);
    if (hit && !hit.inActive && hit.restaurantId) {
      const rid = hit.restaurantId;
      const nextQty = currentQty + delta;
      setQueuedCarts((prev) => {
        const group = prev[rid];
        if (!group) return prev;
        const nextItems =
          nextQty <= 0
            ? group.items.filter((it) => it.dish_id !== dishId)
            : group.items.map((it) => (it.dish_id === dishId ? { ...it, quantity: nextQty } : it));
        if (nextItems.length === 0) {
          const copy = { ...prev };
          delete copy[rid];
          return copy;
        }
        return { ...prev, [rid]: { ...group, items: nextItems } };
      });
      return;
    }
    enqueueCart(() =>
      delta > 0 ? api.addToCart(dishId, delta, false) : api.updateQty(dishId, currentQty + delta),
    )
      .then(setCart)
      .catch((e) => setError((e as Error).message));
  }

  async function activateQueuedCart(restaurantId: string) {
    const target = queuedCarts[restaurantId];
    if (!target || target.items.length === 0) return;
    setError(null);
    try {
      snapshotActiveCart(cart);
      setQueuedCarts((prev) => {
        const copy = { ...prev };
        delete copy[restaurantId];
        return copy;
      });
      let updated: CartView | null = null;
      for (let i = 0; i < target.items.length; i += 1) {
        const it = target.items[i];
        updated = await enqueueCart(() => api.addToCart(it.dish_id, it.quantity, i === 0));
      }
      if (updated) setCart(updated);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function watchOrderEvents(orderId: string) {
    const ctrl = new AbortController();
    streamSSE(`/api/orders/${orderId}/events`, { signal: ctrl.signal }, (ev, data) => {
      if (ev === "status" && typeof data.status === "string") {
        setMessages((prev) => {
          const entryId = `ord-${orderId}-${data.status}`;
          if (prev.some((m) => m.id === entryId)) return prev;
          return [...prev, { id: entryId, role: "status", text: `Order ${orderId}: ${data.status}` }];
        });
        refreshSide().catch(() => {});
      }
    }).catch(() => {});
  }

  async function handleAuth(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const res =
        authMode === "login"
          ? await api.login(email, password)
          : await api.signup({
              email,
              password,
              city,
              address: address || undefined,
              diet,
              allergens,
              default_budget: budget ? Number(budget) : null,
            });
      applyProfile(res.profile);
      await refreshSide();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleSaveProfile(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const updated = await api.updateProfile({
        city,
        address,
        diet,
        allergens,
        default_budget: budget ? Number(budget) : null,
      });
      applyProfile(updated);
      setRestaurants([]);
      setSelectedMenu(null);
      setShowProfile(false);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleDeleteAccount() {
    if (!window.confirm("Permanently delete your account, orders, and profile data?")) return;
    setError(null);
    try {
      await api.deleteAccount();
      setProfile(null);
      setCart(null);
      setOrders([]);
      setMessages([]);
      setRestaurants([]);
      setSelectedMenu(null);
      setShowProfile(false);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function sendChat(text: string) {
    if (!text.trim() || sending) return;
    setError(null);
    setGenieOpen(true);
    setSending(true);
    setInput("");
    const userMsg: ChatEntry = { id: `u-${Date.now()}`, role: "user", text };
    const assistantId = `a-${Date.now()}`;
    const toolLog: ToolTrace[] = [];
    let latestPreview: PreviewData | null = null;
    setMessages((prev) => [...prev, userMsg, { id: assistantId, role: "assistant", text: "Checking options", tools: [] }]);

    try {
      await streamSSE(
        "/api/chat",
        { method: "POST", body: { message: text, conversation_id: convId } },
        (ev, data) => {
          if (ev === "conversation" && typeof data.conversation_id === "string") {
            setConvId(data.conversation_id);
          } else if (ev === "tool_call") {
            toolLog.push(data as unknown as ToolTrace);
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, tools: [...toolLog] } : m))
            );
          } else if (ev === "preview") {
            latestPreview = data as unknown as PreviewData;
            setAckBudget(false);
            setAckHighValue(false);
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, preview: latestPreview } : m))
            );
          } else if (ev === "order" && typeof data.order_id === "string") {
            watchOrderEvents(data.order_id);
          } else if (ev === "token" && typeof data.text === "string") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, text: data.text as string, tools: [...toolLog], preview: latestPreview }
                  : m
              )
            );
          } else if (ev === "error" && typeof data.message === "string") {
            setError(data.message);
          }
        }
      );
      await refreshSide();
    } catch (err) {
      setError((err as Error).message);
      setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, text: "Request failed" } : m)));
    } finally {
      setSending(false);
    }
  }

  async function handleOtpFlow(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      if (!otpChallengeId) {
        const res = await api.requestOtp(otpIdentifier);
        setOtpChallengeId(res.challenge_id);
        setDevOtpHint(res.dev_otp || null);
      } else {
        const res = await api.verifyOtp({
          challenge_id: otpChallengeId,
          code: otpCode,
          city,
          diet,
          allergens,
        });
        applyProfile(res.profile);
        setOtpChallengeId(null);
        setOtpCode("");
        setDevOtpHint(null);
        await refreshSide();
      }
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleConfirmPreview(preview: PreviewData) {
    setError(null);
    try {
      const placed = await api.placeOrder({
        confirmation_id: preview.confirmation_id,
        acknowledge_over_budget: preview.requires_budget_ack ? ackBudget : false,
        acknowledge_high_value: preview.requires_high_value_ack ? ackHighValue : false,
      });
      const pay = await api.createPaymentIntent({
        order_id: placed.order_id,
        method: payMethod,
        idempotency_key: `idem-${preview.confirmation_id.slice(0, 24)}`,
      });
      setMessages((prev) => [
        ...prev,
        {
          id: `conf-${placed.order_id}`,
          role: "status",
          text: `Order ${placed.order_id} placed · ₹${pay.amount_rs.toFixed(2)} via ${payMethod} (${pay.status}) · ETA ${placed.eta_minutes} min`,
        },
      ]);
      setCartPreview(null);
      await refreshSide();
      watchOrderEvents(placed.order_id);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handlePreviewFromCart() {
    setError(null);
    try {
      const prev = await api.previewOrder();
      setAckBudget(false);
      setAckHighValue(false);
      setCartPreview(prev);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  if (!authChecked) {
    return (
      <main className="auth-page">
        <p className="muted">Loading Twiggy Genie</p>
      </main>
    );
  }

  if (!profile) {
    return (
      <main className="auth-page">
        <div className="auth-wrap">
                  <div className="auth-header">
            <BrandMark />
            <h1>Twiggy Genie</h1>
          </div>
          <p className="auth-sub">Order food across 6 Indian cities with diet, allergen, and budget guardrails enforced in code.</p>
          <div className="tab-row" style={{ gridTemplateColumns: "1fr 1fr 1fr" }} role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={authMode === "login"}
              className={authMode === "login" ? "active-tab" : ""}
              onClick={() => { setAuthMode("login"); setError(null); }}
            >
              Log in
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={authMode === "otp"}
              className={authMode === "otp" ? "active-tab" : ""}
              onClick={() => { setAuthMode("otp"); setError(null); }}
            >
              OTP
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={authMode === "signup"}
              className={authMode === "signup" ? "active-tab" : ""}
              onClick={() => { setAuthMode("signup"); setError(null); }}
            >
              Sign up
            </button>
          </div>
          {error && <div className="error-banner" role="alert">{error}</div>}
          {authMode === "otp" ? (
            <form onSubmit={handleOtpFlow}>
              <div className="field">
                <label htmlFor="otp-ident">Phone number or email</label>
                <input
                  id="otp-ident"
                  required
                  value={otpIdentifier}
                  onChange={(e) => setOtpIdentifier(e.target.value)}
                  disabled={!!otpChallengeId}
                  placeholder="+919876543210 or you@example.com"
                />
              </div>
              {otpChallengeId && (
                <div className="field">
                  <label htmlFor="otp-code">6-digit OTP</label>
                  <input
                    id="otp-code"
                    required
                    minLength={6}
                    maxLength={6}
                    inputMode="numeric"
                    value={otpCode}
                    onChange={(e) => setOtpCode(e.target.value)}
                    placeholder="Enter 6-digit code"
                  />
                  {devOtpHint && <p className="muted tabular">Dev OTP: {devOtpHint}</p>}
                </div>
              )}
              <button className="primary" style={{ width: "100%", marginTop: 8 }} type="submit">
                {otpChallengeId ? "Verify OTP" : "Send OTP"}
              </button>
            </form>
          ) : (
          <form onSubmit={handleAuth}>
            <div className="field">
              <label htmlFor="auth-email">Email</label>
              <input
                id="auth-email"
                type="email"
                required
                aria-required="true"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="auth-password">Password</label>
              <input
                id="auth-password"
                type="password"
                required
                aria-required="true"
                autoComplete={authMode === "login" ? "current-password" : "new-password"}
                minLength={authMode === "signup" ? 8 : 1}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            {authMode === "signup" && (
              <>
                <div className="field">
                  <label htmlFor="auth-city">City</label>
                  <select id="auth-city" value={city} onChange={(e) => setCity(e.target.value)}>
                    {CITIES.map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="auth-address">Delivery address (optional)</label>
                  <input id="auth-address" value={address} onChange={(e) => setAddress(e.target.value)} placeholder="Defaults to city center" />
                </div>
                <div className="field">
                  <label htmlFor="auth-diet">Diet</label>
                  <select id="auth-diet" value={diet} onChange={(e) => setDiet(e.target.value as Diet)}>
                    <option value="veg">Vegetarian</option>
                    <option value="jain">Jain</option>
                    <option value="eggetarian">Eggetarian</option>
                    <option value="nonveg">Non-veg</option>
                  </select>
                </div>
                <fieldset className="field-set">
                  <legend>Allergens to block</legend>
                  <div className="chips">
                    {ALLERGENS.map((a) => (
                      <button
                        type="button"
                        key={a}
                        aria-pressed={allergens.includes(a)}
                        className={`chip ${allergens.includes(a) ? "selected" : ""}`}
                        onClick={() => toggleAllergen(a)}
                      >
                        {a}
                      </button>
                    ))}
                  </div>
                </fieldset>
                <div className="field">
                  <label htmlFor="auth-budget">Default budget (₹)</label>
                  <input id="auth-budget" type="number" min={1} value={budget} onChange={(e) => setBudget(e.target.value)} />
                </div>
              </>
            )}
            <button className="primary" style={{ width: "100%", marginTop: 8 }} type="submit">
              {authMode === "login" ? "Log in" : "Create account"}
            </button>
          </form>
          )}
        </div>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <BrandMark />
          <h1>Twiggy Genie</h1>
          <button
            type="button"
            className="brand-loc-btn"
            title="Edit city & delivery address"
            onClick={() => setShowProfile((s) => !s)}
          >
            <LocationPin />
            <span>{profile.city}</span>
            <span className="muted" style={{ fontSize: "0.75rem" }}>· Edit</span>
          </button>
        </div>

        <div className="nav-search-wrap">
          <div className="search-box">
            <SearchIcon />
            <label htmlFor="browse-q" className="sr-only">Search restaurants, dishes or cuisines</label>
            <input
              id="browse-q"
              value={bQuery}
              onFocus={() => setShowSuggestions(true)}
              onBlur={() => window.setTimeout(() => setShowSuggestions(false), 180)}
              onChange={(e) => {
                setBQuery(e.target.value);
                setShowSuggestions(true);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  setShowSuggestions(false);
                  loadRestaurants({ q: bQuery });
                }
              }}
              placeholder="Search restaurants, dishes or cuisines"
            />
            {bQuery && (
              <button
                type="button"
                className="search-clear-btn"
                aria-label="Clear search"
                onClick={() => {
                  setBQuery("");
                  loadRestaurants({ q: "" });
                }}
              >
                ×
              </button>
            )}
          </div>

          {showSuggestions && searchSuggestions.length > 0 && (
            <div className="nav-suggestions" role="listbox" aria-label="Search suggestions">
              {searchSuggestions.map((s) => (
                <button
                  key={`${s.kind}-${s.label}`}
                  type="button"
                  role="option"
                  aria-selected={false}
                  className="nav-suggestion-item"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setBQuery(s.query);
                    setShowSuggestions(false);
                    loadRestaurants({ q: s.query });
                  }}
                >
                  <span>{s.label}</span>
                  <span className="muted">{s.kind}</span>
                </button>
              ))}
            </div>
          )}

          <button
            type="button"
            className={`filter-circle-btn ${activeFilterCount > 0 || showFilters ? "active" : ""}`}
            aria-label="Open filters"
            aria-expanded={showFilters}
            onClick={() => setShowFilters((s) => !s)}
          >
            <FilterIcon />
            {activeFilterCount > 0 && <span className="filter-count-dot">{activeFilterCount}</span>}
          </button>
        </div>

        <div className="topbar-actions">
          <button type="button" className="meta-pill" title="Hard dietary constraint (click to edit)" onClick={() => setShowProfile(true)}>
            {DIET_LABELS[profile.diet]}
          </button>
          {profile.allergens.length > 0 && (
            <button type="button" className="meta-pill" title="Blocked allergens (click to edit)" onClick={() => setShowProfile(true)}>
              No {formatAllergenList(profile.allergens)}
            </button>
          )}
          {profile.default_budget && (
            <button type="button" className="meta-pill tabular" title="Preferred soft budget limit (click to edit)" onClick={() => setShowProfile(true)}>
              ₹{profile.default_budget} soft cap
            </button>
          )}
          <div className="account-menu-wrap">
            <button
              type="button"
              className="ghost"
              aria-expanded={showAccountMenu}
              onClick={() => setShowAccountMenu((s) => !s)}
            >
              Account ▾
            </button>
            {showAccountMenu && (
              <div className="account-popover" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setShowProfile(true);
                    setShowAccountMenu(false);
                  }}
                >
                  Profile, diet &amp; allergens
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setShowAccountMenu(false);
                    api.logout().catch(() => {});
                    setProfile(null);
                    setCart(null);
                    setOrders([]);
                    setMessages([]);
                  }}
                >
                  Log out
                </button>
                <button
                  type="button"
                  role="menuitem"
                  style={{ color: "var(--err)" }}
                  onClick={() => {
                    setShowAccountMenu(false);
                    handleDeleteAccount();
                  }}
                >
                  Delete account
                </button>
              </div>
            )}
          </div>
          <button
            type="button"
            className={`nav-cart-btn ${(cart && cart.items.length > 0) || Object.keys(queuedCarts).length > 0 ? "has-items" : ""}`}
            aria-label="View cart"
            aria-expanded={cartOpen}
            onClick={() => setCartOpen(true)}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z" />
              <line x1="3" y1="6" x2="21" y2="6" />
              <path d="M16 10a4 4 0 0 1-8 0" />
            </svg>
            <span>Cart</span>
            <span className="nav-cart-count tabular">
              {(cart ? cart.items.reduce((s, i) => s + i.quantity, 0) : 0) +
                Object.values(queuedCarts).reduce((sum, q) => sum + q.items.reduce((s2, i) => s2 + i.quantity, 0), 0)}
            </span>
          </button>
        </div>
      </header>

      {showFilters && (
        <section className="filter-popover" role="dialog" aria-label="Filters and sorting">
          <div className="cart-head-row">
            <strong>Filters &amp; Sort</strong>
            <div style={{ display: "flex", gap: 8 }}>
              {activeFilterCount > 0 && (
                <button type="button" className="clear-link" onClick={clearAllFilters}>
                  Clear all ({activeFilterCount})
                </button>
              )}
              <button type="button" className="clear-link" onClick={() => setShowFilters(false)}>
                Done
              </button>
            </div>
          </div>
          <div className="filter-popover-grid">
            <div className="field">
              <label htmlFor="flt-cuisine">Cuisine</label>
              <select
                id="flt-cuisine"
                value={bCuisine}
                onChange={(e) => {
                  const val = e.target.value;
                  setBCuisine(val);
                  loadRestaurants({ cuisine: val });
                }}
              >
                {CUISINES.map((c) => <option key={c || "all"} value={c}>{c || "All cuisines"}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="flt-sort">Sort by</label>
              <select id="flt-sort" value={bSort} onChange={(e) => setBSort(e.target.value as "rating" | "eta" | "price")}>
                <option value="rating">Top rated</option>
                <option value="eta">Fastest ETA</option>
                <option value="price">Price: low to high</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="flt-spice">Spice level (0 Mild – 5 Extra Hot)</label>
              <select
                id="flt-spice"
                value={bSpiceMode}
                onChange={(e) => {
                  const val = e.target.value as "any" | "mild" | "spicy";
                  setBSpiceMode(val);
                  loadRestaurants({ spice: val });
                }}
              >
                <option value="any">Any spice level</option>
                <option value="mild">Mild (0–2)</option>
                <option value="spicy">Spicy (3–5)</option>
              </select>
            </div>
          </div>
          <div className="quick-chips" style={{ marginTop: 8 }}>
            <button
              type="button"
              aria-pressed={bFastOnly}
              className={`qchip ${bFastOnly ? "active" : ""}`}
              onClick={() => {
                const next = !bFastOnly;
                setBFastOnly(next);
                loadRestaurants({ fast: next });
              }}
            >
              Delivery ≤25 min
            </button>
            <button
              type="button"
              aria-pressed={bTopRated}
              className={`qchip ${bTopRated ? "active" : ""}`}
              onClick={() => {
                const next = !bTopRated;
                setBTopRated(next);
                loadRestaurants({ topRated: next });
              }}
            >
              Rating ★ 4.0+
            </button>
            <button
              type="button"
              aria-pressed={bUnder200}
              className={`qchip ${bUnder200 ? "active" : ""}`}
              onClick={() => {
                const next = !bUnder200;
                setBUnder200(next);
                loadRestaurants({ under200: next });
              }}
            >
              Under ₹200
            </button>
            <button
              type="button"
              className="qchip"
              onClick={() => {
                setShowFilters(false);
                setShowProfile(true);
              }}
            >
              Diet &amp; Allergens ({DIET_LABELS[profile.diet]})
            </button>
          </div>
        </section>
      )}

      {showProfile && (
        <section id="profile-drawer" aria-label="Profile settings" className="panel profile-drawer">
          <form onSubmit={handleSaveProfile}>
            <div className="profile-grid">
              <div className="field">
                <label htmlFor="prof-city">City</label>
                <select id="prof-city" value={city} onChange={(e) => setCity(e.target.value)}>
                  {CITIES.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </div>
              <div className="field">
                <label htmlFor="prof-address">Delivery address</label>
                <input id="prof-address" value={address} onChange={(e) => setAddress(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="prof-diet">Diet (hard constraint)</label>
                <select id="prof-diet" value={diet} onChange={(e) => setDiet(e.target.value as Diet)}>
                  <option value="veg">Vegetarian</option>
                  <option value="jain">Jain</option>
                  <option value="eggetarian">Eggetarian</option>
                  <option value="nonveg">Non-veg</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="prof-budget">Soft budget cap (₹)</label>
                <input id="prof-budget" type="number" min={1} value={budget} onChange={(e) => setBudget(e.target.value)} />
              </div>
            </div>
            <fieldset className="field-set">
              <legend>Allergens to block (Peanuts &amp; Tree nuts tracked separately)</legend>
              <div className="chips">
                {ALLERGENS.map((a) => (
                  <button
                    type="button"
                    key={a}
                    aria-pressed={allergens.includes(a)}
                    className={`chip ${allergens.includes(a) ? "selected" : ""}`}
                    onClick={() => toggleAllergen(a)}
                  >
                    {formatAllergenList([a])}
                  </button>
                ))}
              </div>
            </fieldset>
            <div className="profile-actions">
              <div style={{ display: "flex", gap: 8 }}>
                <button type="submit" className="primary">Save preferences</button>
                <button type="button" onClick={() => setShowProfile(false)}>Close</button>
              </div>
              <button type="button" className="danger" onClick={handleDeleteAccount}>
                Delete account
              </button>
            </div>
          </form>
        </section>
      )}

      <main className="workspace">
        <section className="panel" aria-label="Food discovery">
          <div className="browse-body">
            {pendingSwitch && (
              <div className="switch-confirm-bar floating-switch-bar" role="alert">
                <span>
                  Your cart has items from <strong>{cart?.restaurant_name}</strong>. Replace cart with{" "}
                  <strong>{pendingSwitch.label}</strong>?
                </span>
                <div className="confirm-bar-actions">
                  <button
                    type="button"
                    className="primary"
                    onClick={async () => {
                      try {
                        const replaced = await api.addToCart(pendingSwitch.dishId, 1, true);
                        setCart(replaced);
                        setPendingSwitch(null);
                      } catch (e2) {
                        setError((e2 as Error).message);
                      }
                    }}
                  >
                    Replace cart
                  </button>
                  <button type="button" onClick={() => setPendingSwitch(null)}>Keep current</button>
                </div>
              </div>
            )}

            {error && (
              <div className="error-banner" role="alert" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span>{error}</span>
                <button type="button" style={{ minHeight: 28, padding: "2px 10px", fontSize: "0.75rem" }} onClick={() => loadRestaurants()}>
                  Retry
                </button>
              </div>
            )}

            {selectedMenu ? (
              <>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  <div>
                    <strong>{selectedMenu.restaurant.name}</strong>
                    <p className="muted tabular">
                      {selectedMenu.restaurant.cuisine} · ★ {selectedMenu.restaurant.rating.toFixed(1)} · {selectedMenu.restaurant.travel_minutes} min travel · {selectedMenu.restaurant.open_hours} IST
                    </p>
                  </div>
                  <button type="button" onClick={() => setSelectedMenu(null)}>Back to restaurants</button>
                </div>
                <div className="dish-list">
                  {selectedMenu.dishes.map((d) => {
                    const inCart = findInAllCarts(d.id);
                    return (
                      <div key={d.id} className="dish-row">
                        <div>
                          <div className="dish-name-row">
                            <FssaiMark vegType={d.veg_type} />
                            <span>{d.name}</span>
                          </div>
                          <div className="dish-meta tabular">
                            {d.jain_friendly ? "Jain · " : ""}Spice {d.spice_level}/5 · {d.prep_minutes}m prep + {selectedMenu.restaurant.travel_minutes}m travel ({d.eta_minutes} min ETA)
                            {d.allergens.length > 0
                              ? ` · Contains: ${formatAllergenList(d.allergens)}`
                              : " · Allergen-free status unverified — confirm with restaurant"}
                          </div>
                          {!d.allowed && d.blocked_reason && <div className="dish-blocked">{d.blocked_reason}</div>}
                        </div>
                        <span className="tabular" style={{ fontWeight: 600 }}>₹{d.price}</span>
                        <div className="action-box">
                          {inCart ? (
                            <div className="stepper-pill">
                              <button
                                type="button"
                                aria-label={`Decrease quantity of ${d.name}`}
                                onClick={() => handleStepDish(d.id, -1, inCart.quantity)}
                              >
                                −
                              </button>
                              <span className="qty-val">{inCart.quantity}</span>
                              <button
                                type="button"
                                aria-label={`Increase quantity of ${d.name}`}
                                onClick={() => handleStepDish(d.id, 1, inCart.quantity)}
                              >
                                +
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className={`btn-swiggy-add ${d.allowed ? "" : "blocked"}`}
                              disabled={!d.allowed}
                              aria-label={`Add ${d.name} to cart`}
                              onClick={() => handleAddDish(d.id, selectedMenu.restaurant.name)}
                            >
                              {d.allowed ? "Add" : "Blocked"}
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            ) : (
              <>
                {!bQuery && activeFilterCount === 0 && (
                  <FeaturedCarousel
                    slides={posterSlides}
                    onSelectDish={(dishId, restName) => handleAddDish(dishId, restName)}
                    onSelectCuisine={(c) => {
                      setBCuisine(c);
                      loadRestaurants({ cuisine: c });
                    }}
                  />
                )}

                {browseLoading && (
                  <div className="rest-grid" aria-label="Loading restaurants">
                    {[0, 1, 2, 3].map((k) => <div key={k} className="skeleton-card" />)}
                  </div>
                )}

                {!browseLoading && feed && (feed.your_usual.length > 0 || feed.popular_picks.length > 0) && !bQuery && activeFilterCount === 0 && (
                  <div className="recs-block">
                    {feed.your_usual.length > 0 && (
                      <div className="recs-section">
                        <h3 className="recs-heading">Order again (Your usual)</h3>
                        <div className="recs-grid">
                          {feed.your_usual.map((p) => {
                            const inCart = findInAllCarts(p.dish_id);
                            return (
                              <div key={p.dish_id} className="rec-card">
                                <img
                                  className="rec-thumb"
                                  src={getDishImage(p.name, p.cuisine)}
                                  alt={p.name}
                                  loading="lazy"
                                  onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = "none"; }}
                                />
                                <div className="rec-content">
                                  <div className="rec-top">
                                    <span className="cart-item-label" style={{ whiteSpace: "normal" }}>
                                      {p.veg_type && <FssaiMark vegType={p.veg_type} />}
                                      <strong>{p.name}</strong>
                                    </span>
                                    <span className="rating-badge">★ {p.rating.toFixed(1)}</span>
                                  </div>
                                  <span className="muted tabular">
                                    {p.restaurant_name} · {p.eta_minutes} min
                                    {p.prep_minutes != null && p.travel_minutes != null ? ` (${p.prep_minutes}m + ${p.travel_minutes}m)` : ""}
                                  </span>
                                  <span className="muted" style={{ fontSize: "0.7rem" }}>
                                    {p.allergens && p.allergens.length > 0
                                      ? `Contains: ${formatAllergenList(p.allergens)}`
                                      : "Confirm cross-contamination with restaurant"}
                                  </span>
                                  <div className="rec-bottom">
                                    <span className="tabular rec-price">₹{p.price}</span>
                                    <div className="action-box">
                                      {inCart ? (
                                        <div className="stepper-pill">
                                          <button type="button" aria-label={`Decrease ${p.name}`} onClick={() => handleStepDish(p.dish_id, -1, inCart.quantity)}>−</button>
                                          <span className="qty-val">{inCart.quantity}</span>
                                          <button type="button" aria-label={`Increase ${p.name}`} onClick={() => handleStepDish(p.dish_id, 1, inCart.quantity)}>+</button>
                                        </div>
                                      ) : (
                                        <button type="button" className="btn-swiggy-add" onClick={() => handleAddDish(p.dish_id, p.restaurant_name)}>Add</button>
                                      )}
                                    </div>
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                    {feed.popular_picks.length > 0 && (
                      <div className="recs-section">
                        <h3 className="recs-heading">{feed.time_slot_label}</h3>
                        <div className="recs-grid">
                          {feed.popular_picks.map((p) => {
                            const inCart = findInAllCarts(p.dish_id);
                            return (
                              <div key={p.dish_id} className="rec-card">
                                <img
                                  className="rec-thumb"
                                  src={getDishImage(p.name, p.cuisine)}
                                  alt={p.name}
                                  loading="lazy"
                                  onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = "none"; }}
                                />
                                <div className="rec-content">
                                  <div className="rec-top">
                                    <span className="cart-item-label" style={{ whiteSpace: "normal" }}>
                                      {p.veg_type && <FssaiMark vegType={p.veg_type} />}
                                      <strong>{p.name}</strong>
                                    </span>
                                    <span className="rating-badge">★ {p.rating.toFixed(1)}</span>
                                  </div>
                                  <span className="muted tabular">
                                    {p.restaurant_name} · {p.eta_minutes} min
                                    {p.prep_minutes != null && p.travel_minutes != null ? ` (${p.prep_minutes}m + ${p.travel_minutes}m)` : ""}
                                  </span>
                                  <span className="muted" style={{ fontSize: "0.7rem" }}>
                                    {p.allergens && p.allergens.length > 0
                                      ? `Contains: ${formatAllergenList(p.allergens)}`
                                      : "Confirm cross-contamination with restaurant"}
                                  </span>
                                  <div className="rec-bottom">
                                    <span className="tabular rec-price">₹{p.price}</span>
                                    <div className="action-box">
                                      {inCart ? (
                                        <div className="stepper-pill">
                                          <button type="button" aria-label={`Decrease ${p.name}`} onClick={() => handleStepDish(p.dish_id, -1, inCart.quantity)}>−</button>
                                          <span className="qty-val">{inCart.quantity}</span>
                                          <button type="button" aria-label={`Increase ${p.name}`} onClick={() => handleStepDish(p.dish_id, 1, inCart.quantity)}>+</button>
                                        </div>
                                      ) : (
                                        <button type="button" className="btn-swiggy-add" onClick={() => handleAddDish(p.dish_id, p.restaurant_name)}>Add</button>
                                      )}
                                    </div>
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {!browseLoading && (
                  <>
                    <div className="results-meta-row">
                      <span>Restaurants near you · {restaurants.length} open in {profile.city}</span>
                      <span>Fastest dish ETA shown per restaurant</span>
                    </div>

                    {restaurants.length === 0 ? (
                      <div className="empty-state" style={{ padding: "24px 0" }}>
                        <h3>No matching restaurants</h3>
                        <p>Try clearing a filter or switching your cuisine in {profile.city}.</p>
                        <button type="button" onClick={clearAllFilters}>Reset all filters</button>
                      </div>
                    ) : (
                      <div className="rest-grid">
                        {[...restaurants]
                          .sort((a, b) => {
                            if (bSort === "eta") return a.eta_minutes - b.eta_minutes;
                            if (bSort === "price") return a.price_band - b.price_band;
                            return b.rating - a.rating;
                          })
                          .map((r) => (
                            <button key={r.id} type="button" className="rest-card" onClick={() => openMenu(r.id)}>
                              <div className={`rest-media ${cuisineSlug(r.cuisine)}`}>
                                <img
                                  src={getRestaurantCover(r.cuisine, r.matching_dishes)}
                                  alt={`${r.cuisine} dishes at ${r.name}`}
                                  loading="lazy"
                                  onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = "none"; }}
                                />
                                <div className="rest-media-scrim" />
                                <span className="rest-eta-overlay">From {r.eta_minutes} min</span>
                              </div>
                              <div className="rest-body">
                                <div className="rest-title-row">
                                  <strong>{r.name}</strong>
                                  <span className={`rating-badge ${r.rating < 4.0 ? "mid" : ""}`}>★ {r.rating.toFixed(1)}</span>
                                </div>
                                <span className="muted tabular">{r.cuisine} · {r.distance_km.toFixed(1)} km · {formatOpenLabel(r.open_hours)}</span>
                                {r.matching_dishes && r.matching_dishes.length > 0 && (
                                  <div className="rest-preview-dishes">
                                    {r.matching_dishes.slice(0, 2).map((d) => (
                                      <span key={d.id} className="dish-chip" title={`${d.name} · ₹${d.price}`}>
                                        <span className="dish-chip-name">{d.name}</span>
                                        <span className="dish-chip-price">₹{d.price}</span>
                                      </span>
                                    ))}
                                  </div>
                                )}
                              </div>
                            </button>
                          ))}
                      </div>
                    )}

                    {allDishes.length > 0 && (
                      <div className="recs-section" style={{ marginTop: 22 }}>
                        <div className="results-meta-row" style={{ marginBottom: 10 }}>
                          <span>All dishes near you ({allDishes.length} items)</span>
                          <span>Filtered by {DIET_LABELS[profile.diet]} &amp; allergen rules</span>
                        </div>
                        <div className="recs-grid">
                          {allDishes.map((p) => {
                            const inCart = findInAllCarts(p.dish_id);
                            return (
                              <div key={p.dish_id} className="rec-card">
                                <img
                                  className="rec-thumb"
                                  src={getDishImage(p.name, p.cuisine)}
                                  alt={p.name}
                                  loading="lazy"
                                  onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = "none"; }}
                                />
                                <div className="rec-info">
                                  <div className="rec-top">
                                    <span className="rec-title">
                                      <FssaiMark vegType={p.veg_type || "veg"} />
                                      <strong>{p.name}</strong>
                                    </span>
                                    <span className="rating-badge">★ {p.rating.toFixed(1)}</span>
                                  </div>
                                  <span className="muted tabular rec-meta">
                                    {p.restaurant_name} · {p.eta_minutes} min
                                    {p.prep_minutes != null && p.travel_minutes != null ? ` (${p.prep_minutes}m + ${p.travel_minutes}m)` : ""}
                                  </span>
                                  <span className="muted" style={{ fontSize: "0.7rem" }}>
                                    {p.allergens && p.allergens.length > 0
                                      ? `Contains: ${formatAllergenList(p.allergens)}`
                                      : "Confirm cross-contamination with restaurant"}
                                  </span>
                                  <div className="rec-bottom">
                                    <span className="tabular rec-price">₹{p.price}</span>
                                    <div className="action-box">
                                      {inCart ? (
                                        <div className="stepper-pill">
                                          <button type="button" aria-label={`Decrease ${p.name}`} onClick={() => handleStepDish(p.dish_id, -1, inCart.quantity)}>−</button>
                                          <span className="qty-val">{inCart.quantity}</span>
                                          <button type="button" aria-label={`Increase ${p.name}`} onClick={() => handleStepDish(p.dish_id, 1, inCart.quantity)}>+</button>
                                        </div>
                                      ) : (
                                        <button type="button" className="btn-swiggy-add" onClick={() => handleAddDish(p.dish_id, p.restaurant_name)}>Add</button>
                                      )}
                                    </div>
                                  </div>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </>
            )}
          </div>
        </section>
      </main>

      {cartOpen && (
        <div className="cart-drawer-backdrop" onClick={() => setCartOpen(false)}>
          <aside className="panel cart-drawer" role="dialog" aria-label="Cart and orders" onClick={(e) => e.stopPropagation()}>
            <div className="side-section">
              <div className="cart-head-row">
                <h2>
                  Live cart
                  {(() => {
                    const totalQty =
                      (cart ? cart.items.reduce((s, i) => s + i.quantity, 0) : 0) +
                      Object.values(queuedCarts).reduce((sum, q) => sum + q.items.reduce((s2, i) => s2 + i.quantity, 0), 0);
                    return totalQty > 0 ? ` (${totalQty})` : "";
                  })()}
                </h2>
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  {((cart && cart.items.length > 0) || Object.keys(queuedCarts).length > 0) && !confirmClear && (
                    <button type="button" className="clear-link" onClick={() => setConfirmClear(true)}>
                      Clear
                    </button>
                  )}
                  <button
                    type="button"
                    className="ghost"
                    aria-label="Close cart"
                    style={{ minHeight: 30, padding: "2px 10px" }}
                    onClick={() => setCartOpen(false)}
                  >
                    ✕
                  </button>
                </div>
              </div>
            {confirmClear && (
              <div className="clear-confirm-bar" role="alert" style={{ marginBottom: 8 }}>
                <span>Clear all items?</span>
                <div className="confirm-bar-actions">
                  <button
                    type="button"
                    className="danger"
                    onClick={() => {
                      api.clearCart().then(setCart);
                      setQueuedCarts({});
                      setConfirmClear(false);
                    }}
                  >
                    Yes, clear
                  </button>
                  <button type="button" onClick={() => setConfirmClear(false)}>Keep</button>
                </div>
              </div>
            )}
            {!cart || cart.items.length === 0 ? (
              <p className="muted">Your cart is empty. Add a dish or ask Genie AI.</p>
            ) : (
              <>
                <p className="muted tabular" style={{ marginBottom: 4 }}>
                  <strong>{cart.restaurant_name}</strong> · ETA {cart.eta_minutes} min
                  {cart.prep_minutes != null && cart.travel_minutes != null ? ` (${cart.prep_minutes}m + ${cart.travel_minutes}m)` : ""}
                </p>
                {cart.delivery_address && (
                  <p className="muted" style={{ marginBottom: 10, fontSize: "0.75rem" }}>
                    Deliver to: {cart.delivery_address}
                  </p>
                )}
                {cart.items.map((it) => {
                  const updateFn = it.item_type === "addon" ? api.updateAddonQty : api.updateQty;
                  return (
                    <div key={it.dish_id} className="cart-row">
                      <span className="cart-item-label">
                        <FssaiMark vegType={it.veg_type} />
                        <span>{it.name}</span>
                      </span>
                      <div className="stepper-pill">
                        <button
                          type="button"
                          aria-label={`Decrease quantity of ${it.name}`}
                          onClick={() => updateFn(it.dish_id, it.quantity - 1).then(setCart).catch((e) => setError(e.message))}
                        >
                          −
                        </button>
                        <span className="qty-val" aria-label={`Quantity ${it.quantity}`}>{it.quantity}</span>
                        <button
                          type="button"
                          aria-label={`Increase quantity of ${it.name}`}
                          onClick={() => updateFn(it.dish_id, it.quantity + 1).then(setCart).catch((e) => setError(e.message))}
                        >
                          +
                        </button>
                      </div>
                      <span className="tabular" style={{ fontWeight: 600 }}>₹{it.line_total}</span>
                    </div>
                  );
                })}
                {upsells && (
                  <div className="delivery-nudge">
                    <div className="delivery-nudge-text">
                      {upsells.amount_for_free_delivery_rs === 0 ? (
                        <span className="nudge-ok">Free delivery unlocked (item subtotal ≥ ₹{upsells.free_delivery_threshold_rs})</span>
                      ) : upsells.free_delivery_within_budget === false ? (
                        <span>
                          Free delivery starts at ₹{upsells.free_delivery_threshold_rs} (above your ₹{profile.default_budget} soft cap)
                        </span>
                      ) : (
                        <span>
                          Add <strong className="tabular">₹{upsells.amount_for_free_delivery_rs}</strong> food subtotal for free delivery (₹{upsells.free_delivery_threshold_rs}+)
                        </span>
                      )}
                    </div>
                    {upsells.free_delivery_within_budget !== false && (
                      <div className="delivery-nudge-bar" aria-hidden="true">
                        <div
                          className="delivery-nudge-fill"
                          style={{
                            width: `${Math.min(100, Math.round((cart.subtotal / upsells.free_delivery_threshold_rs) * 100))}%`,
                          }}
                        />
                      </div>
                    )}
                  </div>
                )}
                {upsells && upsells.addons.length > 0 && (
                  <div className="upsell-box">
                    <div className="upsell-title">Complete your meal (within budget)</div>
                    <div className="upsell-list">
                      {upsells.addons.map((a) => (
                        <div key={a.id} className="upsell-row">
                          <div className="upsell-info">
                            <span className="cart-item-label">
                              <FssaiMark vegType={a.veg_type} />
                              <span>{a.name}</span>
                            </span>
                            <span className="muted tabular">₹{a.price}</span>
                          </div>
                          <button
                            type="button"
                            className="upsell-add-btn"
                            aria-label={`Add ${a.name} to cart`}
                            onClick={() => api.addAddonToCart(a.id, 1).then(setCart).catch((e) => setError(e.message))}
                          >
                            + Add
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {cart.bill_breakdown ? (
                  <div className="bill-mini">
                    <div className="bill-mini-row"><span>Item total</span><span>₹{cart.bill_breakdown.item_total_rs}</span></div>
                    <div className="bill-mini-row"><span>Packaging</span><span>₹{cart.bill_breakdown.packaging_fee_rs}</span></div>
                    <div className="bill-mini-row">
                      <span>Delivery fee</span>
                      <span>{cart.bill_breakdown.free_delivery_applied ? "Free" : `₹${cart.bill_breakdown.delivery_fee_rs}`}</span>
                    </div>
                    <div className="bill-mini-row"><span>Platform fee</span><span>₹{cart.bill_breakdown.platform_fee_rs}</span></div>
                    <div className="bill-mini-row">
                      <span>
                        GST (5% on ₹{cart.bill_breakdown.taxable_food_rs ?? cart.bill_breakdown.item_total_rs + cart.bill_breakdown.packaging_fee_rs} + 18% on ₹{cart.bill_breakdown.platform_fee_rs})
                      </span>
                      <span>₹{cart.bill_breakdown.gst_total_rs.toFixed(2)}</span>
                    </div>
                    <div className="bill-mini-total">
                      <span>To pay</span>
                      <span>₹{cart.bill_breakdown.grand_total_rs.toFixed(2)}</span>
                    </div>
                  </div>
                ) : (
                  <div className="total-line">
                    <span>Subtotal</span>
                    <span>₹{cart.subtotal}</span>
                  </div>
                )}
                {cart.warnings.length > 0 && <div className="warning-box" role="alert">{cart.warnings.join(" ")}</div>}

                {cartPreview ? (
                  <div className="preview-card" role="region" aria-label="Review order">
                    <h4>Confirm &amp; choose payment</h4>
                    <div className="field" style={{ marginTop: 8, marginBottom: 4 }}>
                      <label htmlFor="cart-pay-method">Payment method</label>
                      <select
                        id="cart-pay-method"
                        value={payMethod}
                        onChange={(e) => setPayMethod(e.target.value as "UPI" | "CARD" | "WALLET" | "COD")}
                      >
                        <option value="UPI">UPI</option>
                        <option value="CARD">Card</option>
                        <option value="WALLET">Wallet</option>
                        <option value="COD">Cash on Delivery</option>
                      </select>
                    </div>
                    {cartPreview.requires_budget_ack && (
                      <label className="ack-row">
                        <input type="checkbox" checked={ackBudget} onChange={(e) => setAckBudget(e.target.checked)} />
                        Confirm over-budget order
                      </label>
                    )}
                    {cartPreview.requires_high_value_ack && (
                      <label className="ack-row">
                        <input type="checkbox" checked={ackHighValue} onChange={(e) => setAckHighValue(e.target.checked)} />
                        Confirm high-value order (&gt;₹2,000)
                      </label>
                    )}
                    <div className="preview-actions">
                      <button type="button" className="primary" onClick={() => handleConfirmPreview(cartPreview)}>
                        Place order
                      </button>
                      <button type="button" onClick={() => setCartPreview(null)}>Back</button>
                    </div>
                  </div>
                ) : (
                  <button type="button" className="primary" style={{ width: "100%", marginTop: 12 }} onClick={handlePreviewFromCart}>
                    Review order · ₹{cart.bill_breakdown ? cart.bill_breakdown.grand_total_rs.toFixed(2) : cart.subtotal}
                  </button>
                )}
              </>
            )}
            {Object.values(queuedCarts).length > 0 && (
              <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px dashed var(--line)" }}>
                <p className="muted" style={{ fontSize: "0.75rem", marginBottom: 8 }}>
                  Other restaurant in your tray (checkout separately)
                </p>
                {Object.values(queuedCarts).map((qc) => {
                  const qSub = qc.items.reduce((s, i) => s + i.unit_price * i.quantity, 0);
                  return (
                    <div key={qc.restaurant_id} className="bill-card" style={{ marginBottom: 8 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                        <strong style={{ fontSize: "0.85rem" }}>{qc.restaurant_name}</strong>
                        <button
                          type="button"
                          className="primary"
                          style={{ minHeight: 28, padding: "2px 10px", fontSize: "0.75rem" }}
                          onClick={() => activateQueuedCart(qc.restaurant_id)}
                        >
                          Checkout this
                        </button>
                      </div>
                      {qc.items.map((it) => (
                        <div key={it.dish_id} className="cart-row">
                          <span className="cart-item-label">{it.name}</span>
                          <div className="stepper-pill">
                            <button type="button" onClick={() => handleStepDish(it.dish_id, -1, it.quantity)}>−</button>
                            <span className="qty-val">{it.quantity}</span>
                            <button type="button" onClick={() => handleStepDish(it.dish_id, 1, it.quantity)}>+</button>
                          </div>
                          <span className="tabular">₹{it.unit_price * it.quantity}</span>
                        </div>
                      ))}
                      <div className="bill-row" style={{ marginTop: 4 }}>
                        <span>Items subtotal</span>
                        <span className="tabular">₹{qSub}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
          <div className="side-section">
            <h2>Orders</h2>
            {orders.length === 0 ? (
              <p className="muted">No orders placed yet.</p>
            ) : (
              orders.slice(0, 5).map((o) => {
                const stageIdx = ORDER_STAGES.indexOf(o.status);
                return (
                  <div key={o.order_id} className="order-card">
                    <strong>
                      <span className="tabular">{o.order_id}</span>
                      <span>{o.status}</span>
                    </strong>
                    <p className="muted tabular">{o.restaurant_name} · ₹{o.total} · ETA {o.eta_minutes} min</p>
                    {stageIdx >= 0 && (
                      <div className="order-steps" aria-hidden="true">
                        {ORDER_STAGES.map((st, idx) => (
                          <span key={st} className={`order-step-dot ${idx <= stageIdx ? "done" : ""}`} />
                        ))}
                      </div>
                    )}
                    {(o.status === "PLACED" || o.status === "ACCEPTED") && (
                      <button
                        type="button"
                        style={{ marginTop: 4, minHeight: 32, padding: "4px 10px", fontSize: "0.75rem" }}
                        onClick={() => api.cancelOrder(o.order_id).then(() => refreshSide()).catch((e) => setError(e.message))}
                      >
                        Cancel order
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </aside>
        </div>
      )}

      {((cart && cart.items.length > 0) || Object.keys(queuedCarts).length > 0) && (
        <div className="floating-cart-bar" role="region" aria-label="Cart summary">
          <span className="tabular">
            <strong>
              {(cart ? cart.items.reduce((s, i) => s + i.quantity, 0) : 0) +
                Object.values(queuedCarts).reduce((sum, q) => sum + q.items.reduce((s2, i) => s2 + i.quantity, 0), 0)}{" "}
              item(s)
            </strong>{" "}
            · ₹
            {(
              (cart?.bill_breakdown ? cart.bill_breakdown.grand_total_rs : cart?.subtotal ?? 0) +
              Object.values(queuedCarts).reduce(
                (sum, q) => sum + q.items.reduce((s2, i) => s2 + i.unit_price * i.quantity, 0),
                0,
              )
            ).toFixed(2)}
          </span>
          <button
            type="button"
            className="primary"
            style={{ minHeight: 32, padding: "4px 14px" }}
            onClick={() => setCartOpen(true)}
          >
            View cart
          </button>
        </div>
      )}

      <FloatingGenie
        open={genieOpen}
        onToggle={setGenieOpen}
        messages={messages}
        input={input}
        onInputChange={setInput}
        sending={sending}
        onSend={sendChat}
        payMethod={payMethod}
        onPayMethodChange={setPayMethod}
        ackBudget={ackBudget}
        onAckBudgetChange={setAckBudget}
        ackHighValue={ackHighValue}
        onAckHighValueChange={setAckHighValue}
        onConfirmPreview={handleConfirmPreview}
        onApplySearch={(q) => {
          setBQuery(q);
          loadRestaurants({ q });
        }}
      />
    </div>
  );
}
