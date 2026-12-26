const API_BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

export type Profile = {
  diet: string
  city: string
  address_line: string | null
  default_budget_inr: number | null
  allergens: string[]
  lat: number | null
  lng: number | null
}

export type Restaurant = {
  id: string
  name: string
  city: string
  cuisine: string
  description: string | null
  rating: number
  price_band: number
  is_open: boolean
  source_open_hours: string
  is_currently_open: boolean
  safe_dish_count: number | null
  eta: { prep_minutes: number | null; travel_minutes: number | null; eta_minutes: number | null; distance_km: number | null; travel_unknown: boolean }
}

export type Dish = {
  id: string
  restaurant_id: string
  name: string
  veg_type: string
  jain_friendly: boolean
  spice_level: number
  allergens: string[]
  allergens_complete: boolean
  price_inr: number
  prep_minutes: number
  rating: number
  eta: Restaurant['eta']
  allowed_for_user: boolean
  violations: string[]
}

export type CartItem = { dish_id: string; name: string; quantity: number; unit_price_inr: number; line_total_inr: number; veg_type: string; jain_friendly: boolean; allergens: string[]; allergens_complete: boolean; spice_level: number; prep_minutes: number; allowed_for_user: boolean; violations: string[] }
export type Cart = { cart_id: string | null; restaurant_id: string | null; items: CartItem[]; subtotal_inr: number; delivery_fee_inr: number; total_inr: number; requires_high_value_ack: boolean; threshold_inr: number; snapshot_hash: string | null; updated_at: string | null }
export type Order = { id: string; restaurant_id: string; restaurant_name: string | null; status: string; subtotal_inr: number; delivery_fee_inr: number; total_inr: number; eta_minutes: number | null; high_value_acknowledged: boolean; placed_at: string; items: Array<{ dish_name: string; quantity: number; line_total_inr: number }>; status_history: Array<{ from_status: string | null; to_status: string; changed_at: string; note: string | null }> }
export type AuthResponse = { token: string; user: { id: string; email: string | null; is_eval_user: boolean; token_version: number } }

export function getToken() { return localStorage.getItem('twiggy_token') }
export function setToken(token: string) { localStorage.setItem('twiggy_token', token) }
export function clearToken() { localStorage.removeItem('twiggy_token') }

export class ApiError extends Error {
  status: number
  code: string | null

  constructor(message: string, status: number, code: string | null = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

function errorFromResponse(data: unknown, status: number): ApiError {
  const payload = data as { error?: { code?: string; message?: string }; detail?: { code?: string; message?: string } } | null
  const error = payload?.error ?? payload?.detail
  return new ApiError(error?.message ?? `Request failed (${status})`, status, error?.code ?? null)
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  headers.set('Content-Type', 'application/json')
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw errorFromResponse(data, response.status)
  }
  return response.json()
}

export const api = {
  profile: () => request<Profile>('/api/profile'),
  login: (email: string, password: string) => request<AuthResponse>('/api/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }),
  signup: (email: string, password: string, profile: { diet: string; city: string; allergens: string[]; budget: number }) => request<AuthResponse>('/api/auth/signup', { method: 'POST', body: JSON.stringify({ email, password, diet: profile.diet, city: profile.city, allergens: profile.allergens, budget: profile.budget }) }),
  updateProfile: (profile: Partial<Profile>) => request<Profile>('/api/profile', { method: 'PUT', body: JSON.stringify(profile) }),
  restaurants: (query = '') => request<Restaurant[]>(`/api/restaurants${query ? `?${query}` : ''}`),
  menu: (restaurantId: string) => request<{ restaurant: Restaurant; dishes: Dish[]; safe_dish_count: number }>(`/api/restaurants/${restaurantId}/menu`),
  cart: () => request<Cart>('/api/cart'),
  addToCart: (dish_id: string, quantity: number) => request<Cart>('/api/cart/items', { method: 'POST', body: JSON.stringify({ dish_id, quantity }) }),
  updateCart: (dishId: string, quantity: number) => request<Cart>(`/api/cart/items/${dishId}?quantity=${quantity}`, { method: 'PATCH' }),
  removeFromCart: (dishId: string) => request<Cart>(`/api/cart/items/${dishId}`, { method: 'DELETE' }),
  previewOrder: () => request<{ confirmation_id: string; restaurant_name: string; total_inr: number; subtotal_inr: number; delivery_fee_inr: number; eta_minutes: number | null; expires_at: string; preview: string; requires_high_value_ack: boolean }>('/api/orders/preview', { method: 'POST' }),
  placeOrder: (confirmation_id: string, high_value_acknowledged = false) => request<Order>('/api/orders/place', { method: 'POST', body: JSON.stringify({ confirmation_id, high_value_acknowledged }) }),
  orders: () => request<Order[]>('/api/orders'),
  chat: async (body: { conversation_id: string; message: string; confirmation?: { confirmation_id: string; approved: boolean; high_value_acknowledged?: boolean } }, onFrame: (event: string, data: unknown) => void) => {
    const headers = new Headers({ 'Content-Type': 'application/json', Accept: 'text/event-stream' })
    const token = getToken()
    if (token) headers.set('Authorization', `Bearer ${token}`)
    const response = await fetch(`${API_BASE}/api/chat`, { method: 'POST', headers, body: JSON.stringify(body) })
    if (!response.ok) {
      const data = await response.json().catch(() => null)
      throw errorFromResponse(data, response.status)
    }
    const reader = response.body?.getReader()
    if (!reader) return
    const decoder = new TextDecoder()
    let buffer = ''
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() ?? ''
      blocks.forEach((block) => {
        const event = block.match(/^event: (.*)$/m)?.[1]
        const raw = block.match(/^data: (.*)$/m)?.[1]
        if (event && raw) onFrame(event, JSON.parse(raw))
      })
      if (done) break
    }
  },
}
