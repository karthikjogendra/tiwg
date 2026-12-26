export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface Profile {
  user_id: string;
  email: string;
  address: string;
  city: string;
  lat: number;
  lng: number;
  diet: Diet;
  allergens: string[];
  default_budget: number | null;
}

export interface DishSummary {
  id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  eta_minutes: number;
  allowed?: boolean;
  blocked_reason?: string | null;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  price_band: number;
  open_hours: string;
  distance_km: number;
  eta_minutes: number;
  is_open_now?: boolean;
  matching_dishes?: DishSummary[];
}

export interface MenuView {
  restaurant: RestaurantSummary & { is_open_now: boolean; travel_minutes: number };
  dishes: DishSummary[];
}

export interface CartItem {
  dish_id: string;
  item_type?: "dish" | "addon";
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  prep_minutes: number;
}

export interface AddonSummary {
  id: string;
  name: string;
  category: string;
  cuisine: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
}

export interface CartUpsellData {
  free_delivery_threshold_rs: number;
  amount_for_free_delivery_rs: number;
  free_delivery_within_budget?: boolean;
  addons: AddonSummary[];
}

export interface FeedPick {
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant_name: string;
  cuisine: string;
  veg_type?: string;
  jain_friendly?: boolean;
  spice_level?: number;
  allergens?: string[];
  price: number;
  rating: number;
  prep_minutes?: number;
  travel_minutes?: number;
  eta_minutes: number;
  order_count?: number;
}

export interface PersonalizedFeed {
  your_usual: FeedPick[];
  time_slot_label: string;
  popular_picks: FeedPick[];
}

export interface CartView {
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItem[];
  subtotal: number;
  bill_breakdown?: BillBreakdown | null;
  eta_minutes: number | null;
  travel_minutes?: number | null;
  prep_minutes?: number | null;
  delivery_address?: string;
  warnings: string[];
  requires_budget_ack: boolean;
  requires_high_value_ack: boolean;
}

export interface BillBreakdown {
  currency: string;
  item_total_rs: number;
  packaging_fee_rs: number;
  delivery_fee_rs: number;
  platform_fee_rs: number;
  taxable_food_rs?: number;
  gst_food_5pct_paise: number;
  gst_platform_18pct_paise: number;
  gst_food_5pct_rs?: number;
  gst_platform_18pct_rs?: number;
  gst_total_rs: number;
  grand_total_paise: number;
  grand_total_rs: number;
  free_delivery_applied: boolean;
}

export interface PreviewData {
  confirmation_id: string;
  restaurant_id: string;
  restaurant_name: string;
  items: CartItem[];
  total: number;
  bill_breakdown?: BillBreakdown;
  eta_minutes: number;
  delivery_address: string;
  warnings: string[];
  requires_budget_ack: boolean;
  requires_high_value_ack: boolean;
  expires_at: string;
}

export interface OrderData {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  items: CartItem[];
  total: number;
  eta_minutes: number;
  delivery_address: string;
  placed_at: string;
  cancelled_at: string | null;
  events: { status: string; note: string; created_at: string }[];
}

export interface ToolTrace {
  name: string;
  arguments: Record<string, unknown>;
  status: string;
  error_code?: string | null;
  latency_ms: number;
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  const res = await fetch(path, { ...init, headers, credentials: "include" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.message || data.detail || `Request failed (${res.status})`);
  }
  return data as T;
}

function buildFilterQuery(
  params: {
    q?: string;
    cuisine?: string;
    max_price?: string;
    min_rating?: string;
    max_eta?: string;
    min_spice?: string;
    max_spice?: string;
  },
  limit?: number,
): string {
  const sp = new URLSearchParams();
  if (params.q?.trim()) sp.set("q", params.q.trim());
  if (params.cuisine) sp.set("cuisine", params.cuisine);
  if (params.max_price) sp.set("max_price", params.max_price);
  if (params.min_rating) sp.set("min_rating", params.min_rating);
  if (params.max_eta) sp.set("max_eta", params.max_eta);
  if (params.min_spice !== "" && params.min_spice !== undefined) sp.set("min_spice", params.min_spice);
  if (params.max_spice !== "" && params.max_spice !== undefined) sp.set("max_spice", params.max_spice);
  if (limit !== undefined) sp.set("limit", String(limit));
  return sp.toString();
}

export const api = {
  signup: (payload: {
    email: string;
    password: string;
    city: string;
    address?: string;
    diet: Diet;
    allergens: string[];
    default_budget?: number | null;
  }) => req<{ profile: Profile }>("/api/auth/signup", { method: "POST", body: JSON.stringify(payload) }),

  login: (email: string, password: string) =>
    req<{ profile: Profile }>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),

  logout: () => req<{ revoked: boolean }>("/api/auth/logout", { method: "POST" }),
  requestOtp: (identifier: string) =>
    req<{ challenge_id: string; identifier: string; expires_at: string; dev_otp?: string }>(
      "/api/auth/otp/request",
      { method: "POST", body: JSON.stringify({ identifier }) }
    ),
  verifyOtp: (payload: { challenge_id: string; code: string; city: string; diet: Diet; allergens: string[] }) =>
    req<{ profile: Profile }>("/api/auth/otp/verify", { method: "POST", body: JSON.stringify(payload) }),
  createPaymentIntent: (body: { order_id: string; method: string; idempotency_key: string }) =>
    req<{ payment_id: string; status: string; amount_rs: number; provider_order_id: string }>(
      "/api/payments/intents",
      { method: "POST", body: JSON.stringify(body) }
    ),
  getProfile: () => req<Profile>("/api/profile"),
  updateProfile: (patch: Partial<Profile>) =>
    req<Profile>("/api/profile", { method: "PUT", body: JSON.stringify(patch) }),
  deleteAccount: () => req<{ deleted: boolean }>("/api/profile", { method: "DELETE" }),

  searchRestaurants: (params: {
    q?: string;
    cuisine?: string;
    max_price?: string;
    min_rating?: string;
    max_eta?: string;
    min_spice?: string;
    max_spice?: string;
  }) => {
    const qs = buildFilterQuery(params);
    return req<{ restaurants: RestaurantSummary[]; count: number }>(`/api/restaurants${qs ? `?${qs}` : ""}`);
  },
  searchDishes: (params: {
    q?: string;
    cuisine?: string;
    max_price?: string;
    min_rating?: string;
    max_eta?: string;
    min_spice?: string;
    max_spice?: string;
    limit?: number;
  }) => {
    const qs = buildFilterQuery(params, params.limit ?? 180);
    return req<{ dishes: FeedPick[]; count: number }>(`/api/dishes${qs ? `?${qs}` : ""}`);
  },
  getMenu: (restaurantId: string) => req<MenuView>(`/api/restaurants/${restaurantId}/menu`),

  getCart: () => req<CartView>("/api/cart"),
  addToCart: (dishId: string, quantity = 1, replaceCart = false) =>
    req<CartView>("/api/cart/items", {
      method: "POST",
      body: JSON.stringify({ dish_id: dishId, quantity, replace_cart: replaceCart }),
    }),
  updateQty: (dishId: string, quantity: number) =>
    req<CartView>(`/api/cart/items/${dishId}`, { method: "PATCH", body: JSON.stringify({ quantity }) }),
  clearCart: () => req<CartView>("/api/cart", { method: "DELETE" }),
  addAddonToCart: (addonId: string, quantity = 1) =>
    req<CartView>("/api/cart/addons", { method: "POST", body: JSON.stringify({ addon_id: addonId, quantity }) }),
  updateAddonQty: (addonId: string, quantity: number) =>
    req<CartView>(`/api/cart/addons/${addonId}`, { method: "PATCH", body: JSON.stringify({ quantity }) }),
  getRecommendationsFeed: () => req<PersonalizedFeed>("/api/recommendations/feed"),
  getCartUpsells: () => req<CartUpsellData>("/api/recommendations/cart"),

  previewOrder: () => req<PreviewData>("/api/orders/preview", { method: "POST" }),
  placeOrder: (body: { confirmation_id: string; acknowledge_over_budget?: boolean; acknowledge_high_value?: boolean }) =>
    req<OrderData>("/api/orders", {
      method: "POST",
      headers: { "Idempotency-Key": `ord_${body.confirmation_id}` },
      body: JSON.stringify(body),
    }),
  listOrders: () => req<{ orders: OrderData[] }>("/api/orders"),
  cancelOrder: (orderId: string, reason = "Cancelled by user") =>
    req<OrderData>(`/api/orders/${orderId}/cancel`, { method: "POST", body: JSON.stringify({ reason }) }),
};

export async function streamSSE(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal },
  onEvent: (event: string, data: Record<string, unknown>) => void
): Promise<void> {
  const res = await fetch(path, {
    method: options.method || "GET",
    credentials: "include",
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    body: options.body ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  });
  if (!res.ok || !res.body) {
    throw new Error(`Stream failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() || "";

    for (const chunk of chunks) {
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of chunk.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length > 0) {
        try {
          onEvent(eventName, JSON.parse(dataLines.join("\n")));
        } catch {
          // ignore malformed SSE chunk
        }
      }
    }
  }
}
