import { useEffect, useMemo, useState, type CSSProperties, type FormEvent, type ReactNode } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import {
  ArrowUpRight, Bot, ChevronDown, ChevronRight, CircleUserRound, Clock3, Compass, Leaf,
  MapPin, MessageCircle, Minus, PackageCheck, Plus, Search, Send, Settings2, ShoppingBag,
  Sparkles, Star, Store, Utensils, X, Zap,
} from 'lucide-react'
import { api, ApiError, clearToken, getToken, setToken, type Cart, type Dish, type Order, type Profile, type Restaurant } from './api'

type Page = 'home' | 'genie' | 'explore' | 'profile' | 'orders' | 'cart'
type ChatMessage = { id?: string; from: 'genie' | 'you'; text: string; kind?: 'tool' }

const palette = {
  coral: '#d94a36', mint: '#718d62', lilac: '#8c6b55', sky: '#4b7580', yellow: '#d99a32',
}

const demoRestaurants: Restaurant[] = [
  { id: 'demo-1', name: 'Podi & Pearl', city: 'Bengaluru', cuisine: 'South Indian', description: 'Bright plates, smoky spice and a little coastal sunlight.', rating: 4.8, price_band: 2, is_open: true, source_open_hours: '11:00–23:00', is_currently_open: true, safe_dish_count: 14, eta: { prep_minutes: 16, travel_minutes: 8, eta_minutes: 24, distance_km: 2.1, travel_unknown: false } },
  { id: 'demo-2', name: 'Koi Theory', city: 'Bengaluru', cuisine: 'Asian', description: 'Hand-folded dumplings and bowls with a modern Bengaluru pulse.', rating: 4.7, price_band: 3, is_open: true, source_open_hours: '12:00–22:30', is_currently_open: true, safe_dish_count: 11, eta: { prep_minutes: 18, travel_minutes: 11, eta_minutes: 29, distance_km: 3.4, travel_unknown: false } },
  { id: 'demo-3', name: 'Mango Season', city: 'Bengaluru', cuisine: 'Desserts', description: 'Soft serve, caramelised fruit and tiny celebrations.', rating: 4.9, price_band: 2, is_open: true, source_open_hours: '13:00–01:00', is_currently_open: true, safe_dish_count: 9, eta: { prep_minutes: 10, travel_minutes: 6, eta_minutes: 16, distance_km: 1.6, travel_unknown: false } },
]

const demoOrders: Order[] = [
  { id: 'TG-2048', restaurant_id: 'demo-1', restaurant_name: 'Podi & Pearl', status: 'OUT_FOR_DELIVERY', subtotal_inr: 620, delivery_fee_inr: 0, total_inr: 620, eta_minutes: 12, high_value_acknowledged: false, placed_at: new Date().toISOString(), items: [{ dish_name: 'Ghee podi idli', quantity: 2, line_total_inr: 380 }, { dish_name: 'Tender coconut payasam', quantity: 1, line_total_inr: 240 }], status_history: [] },
]

function Logo({ compact = false }: { compact?: boolean }) {
  return <div className="logo" aria-label="Twiggy Genie home"><span className="logo-mark"><span /><span /><span /></span><span className={compact ? 'logo-word compact' : 'logo-word'}>twiggy</span><span className="logo-star">✦</span></div>
}

function Ambient() {
  return <div className="ambient" aria-hidden="true" />
}

function Icon({ page }: { page: Page }) {
  const props = { size: 18, strokeWidth: 1.8 }
  if (page === 'genie') return <Bot {...props} />
  if (page === 'explore') return <Compass {...props} />
  if (page === 'profile') return <CircleUserRound {...props} />
  if (page === 'orders') return <PackageCheck {...props} />
  return <ShoppingBag {...props} />
}

const destinationMeta: Record<Exclude<Page, 'home'>, { label: string; kicker: string; color: string; x: string; y: string; description: string }> = {
  genie: { label: 'Genie', kicker: 'Speak your craving', color: palette.coral, x: '17%', y: '19%', description: 'A little conversation. A very good meal.' },
  explore: { label: 'Explore restaurants', kicker: 'Follow your appetite', color: palette.mint, x: '77%', y: '22%', description: 'Find the places worth going orbit around.' },
  profile: { label: 'My profile', kicker: 'Make it yours', color: palette.lilac, x: '12%', y: '72%', description: 'Your taste, your rules, remembered.' },
  orders: { label: 'My orders', kicker: 'See what is moving', color: palette.sky, x: '78%', y: '74%', description: 'Every delicious little status update.' },
  cart: { label: 'My cart', kicker: 'Almost there', color: palette.yellow, x: '50%', y: '89%', description: 'The final orbit before the first bite.' },
}

function Destination({ page, active, onOpen }: { page: Exclude<Page, 'home'>; active: boolean; onOpen: (page: Page) => void }) {
  const meta = destinationMeta[page]
  return <motion.button className={`destination destination-${page} ${active ? 'active' : ''}`} style={{ left: meta.x, top: meta.y, '--node-color': meta.color } as CSSProperties} onClick={() => onOpen(page)} aria-label={`Open ${meta.label}`}>
    <span className="destination-orbit"><span className="destination-icon"><Icon page={page} /></span></span>
    <span className="destination-copy"><small>{meta.kicker}</small><strong>{meta.label}</strong></span>
  </motion.button>
}

function OrbitalHome({ onOpen, onAuth }: { onOpen: (page: Page) => void; onAuth: () => void }) {
  const [active, setActive] = useState<Page>('home')
  return <main className="home-stage">
    <div className="landing-headline" aria-label="Your cravings, well answered."><span className="headline-rule" /><span>Your cravings, well answered.</span><span className="headline-rule" /></div>
    <button className="home-auth" onClick={onAuth}>{getToken() ? <><CircleUserRound size={16} /> Account</> : <>Sign in <span>/</span> create account</>}</button>
    <div className="home-intro"><span className="eyebrow"><Sparkles size={13} /> modern Indian food discovery</span><p>Start with a mood, a budget, or a delicious hunch. Genie will help you find the right table.</p><button className="primary-button" onClick={() => onOpen('genie')}>Ask Genie <ArrowUpRight size={16} /></button></div>
    <div className="orbit-scene" onMouseLeave={() => setActive('home')}>
      <svg className="orbit-lines" viewBox="0 0 1000 700" aria-hidden="true"><ellipse cx="500" cy="350" rx="355" ry="178" /><ellipse cx="500" cy="350" rx="410" ry="260" transform="rotate(-18 500 350)" /><path d="M128 173 C265 72 730 76 882 218 C1000 328 840 572 638 585 C390 603 150 534 118 374 C95 263 192 196 319 174" /></svg>
      <div className="orbit-spark spark-a" /><div className="orbit-spark spark-b" /><div className="orbit-spark spark-c" />
      {(['genie', 'explore', 'profile', 'orders', 'cart'] as const).map((page) => <Destination key={page} page={page} active={active === page} onOpen={(next) => { setActive(next); onOpen(next) }} />)}
      <motion.button className={`core-ellipse ${active !== 'home' ? 'core-active' : ''}`} onClick={() => setActive('home')} aria-label="Twiggy Genie home">
        <span className="core-inner"><span className="core-label">TWIGGY · FOOD, SORTED</span><Logo /><span className="core-tagline">Your cravings, thoughtfully found.</span><span className="core-pulse"><span /> What are you craving today?</span></span>
      </motion.button>
    </div>
    <div className="landing-editorial"><div className="landing-caption"><span className="eyebrow">A taste of the orbit</span><strong>Somewhere between<br />comfort and curious.</strong><button className="text-button" onClick={() => onOpen('explore')}>Browse the table <ChevronRight size={14} /></button></div><img src="https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=700&q=85" alt="A colourful plate of Indian food" /><img src="https://images.unsplash.com/photo-1565299624946-b28f40a0ae38?auto=format&fit=crop&w=700&q=85" alt="Freshly prepared food on a table" /><div className="landing-note"><span>01</span><p>Restaurants with something to say.<br /><b>Meals worth making room for.</b></p></div></div>
    <div className="home-footer"><span>six cities · one little universe</span><span className="footer-line" /><span>scroll to wander <ChevronDown size={14} /></span></div>
  </main>
}

function PageHeader({ eyebrow, title, subtitle, action }: { eyebrow: string; title: ReactNode; subtitle: string; action?: ReactNode }) {
  return <div className="page-header"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{subtitle}</p></div>{action}</div>
}

function GeniePage({ cart, setPage, onAuth }: { cart: Cart | null; setPage: (page: Page) => void; onAuth: () => void }) {
  const [input, setInput] = useState('')
  const [messages, setMessages] = useState<ChatMessage[]>([{ from: 'genie', text: 'Hi, I’m Genie. Tell me the mood, the budget, or just the very specific thing you can’t stop thinking about.' }])
  const [busy, setBusy] = useState(false)
  const conversationId = useMemo(() => crypto.randomUUID(), [])
  if (!getToken()) {
    return <main className="app-page narrow-page"><PageHeader eyebrow="Genie · sign in required" title={<>Your edible<br /><em>co-pilot is waiting.</em></>} subtitle="Sign in so Genie can use your profile, cart, and ordering permissions." action={<button className="primary-button" onClick={onAuth}>Sign in to Genie <ArrowUpRight size={15} /></button>} /><div className="empty-state panel"><Bot size={30} /><h2>Connect your Twiggy account</h2><p>Genie cannot safely search, edit a cart, or place an order without an authenticated user session.</p></div></main>
  }
  const send = async (text = input) => {
    if (!text.trim() || busy) return
    setInput(''); setMessages((current) => [...current, { id: crypto.randomUUID(), from: 'you', text }]); setBusy(true)
    const responseId = crypto.randomUUID()
    let responseText = ''
    const updateResponse = (chunk: string, replace = false) => {
      if (!chunk) return
      responseText = replace ? chunk : responseText + chunk
      setMessages((current) => {
        const existing = current.findIndex((message) => message.id === responseId)
        if (existing < 0) return [...current, { id: responseId, from: 'genie', text: responseText }]
        return current.map((message, index) => index === existing ? { ...message, text: responseText } : message)
      })
    }
    try {
      await api.chat({ conversation_id: conversationId, message: text }, (event, data) => {
        const payload = data as { delta?: string; message?: string; text?: string; content?: string; question?: string }
        if (event === 'token') updateResponse(payload.delta ?? payload.text ?? payload.content ?? '')
        if ((event === 'assistant' || event === 'message' || event === 'final') && !responseText) updateResponse(payload.message ?? payload.text ?? payload.content ?? '', true)
      })
    } catch (err) {
      const apiError = err instanceof ApiError ? err : null
      if (apiError?.status === 401 || apiError?.status === 403) {
        clearToken()
        setMessages((current) => [...current, { from: 'genie', text: 'Your Twiggy session is no longer valid. Please sign in again.' }])
        onAuth()
      } else {
        setMessages((current) => [...current, { from: 'genie', text: apiError?.message ?? 'Genie could not reach the ordering service. Please try again.' }])
      }
    }
    setBusy(false)
  }
  const suggestions = ['Something spicy, under ₹300', 'A Jain dinner for two', 'Surprise me with dessert']
  return <main className="app-page genie-page"><PageHeader eyebrow="Genie · your edible co-pilot" title={<>Say the thing.<br /><em>We’ll find the feeling.</em></>} subtitle="Natural language in. A thoughtful order out." action={<button className="soft-button" onClick={() => setPage('cart')}><ShoppingBag size={16} /> {cart?.items.length ?? 0} items</button>} />
    <div className="genie-layout"><section className="chat-panel panel"><div className="panel-top"><div className="genie-avatar"><Bot size={19} /></div><div><strong>Genie is listening</strong><span><i className="live-dot" /> ready to explore</span></div><button className="icon-button"><Settings2 size={17} /></button></div><div className="messages" aria-live="polite">{messages.map((message, index) => <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} key={`${message.text}-${index}`} className={`message-row ${message.from}`}><div className="message-bubble">{message.from === 'genie' && <span className="message-spark">✦</span>}{message.text}</div></motion.div>)}{busy && <div className="message-row genie"><div className="message-bubble typing"><span /><span /><span /></div></div>}</div><div className="suggestion-row">{suggestions.map((suggestion) => <button key={suggestion} onClick={() => send(suggestion)}>{suggestion}</button>)}</div><form className="chat-input" onSubmit={(event) => { event.preventDefault(); void send() }}><input value={input} onChange={(event) => setInput(event.target.value)} placeholder="Tell Genie what you’re craving…" aria-label="Message Genie" /><button type="submit" disabled={!input.trim() || busy}><Send size={17} /></button></form></section><CartRail cart={cart} setPage={setPage} /></div>
  </main>
}

function CartRail({ cart, setPage }: { cart: Cart | null; setPage: (page: Page) => void }) {
  return <aside className="cart-rail panel"><div className="rail-title"><span>Your orbiting cart</span><ShoppingBag size={17} /></div>{cart?.items.length ? <>{cart.items.map((item) => <div className="mini-cart-item" key={item.dish_id}><span className="mini-food">◒</span><div><strong>{item.name}</strong><small>{item.quantity} × ₹{item.unit_price_inr}</small></div><b>₹{item.line_total_inr}</b></div>)}<div className="rail-total"><span>Total</span><strong>₹{cart.total_inr}</strong></div><button className="primary-button full" onClick={() => setPage('cart')}>Review order <ArrowUpRight size={15} /></button></> : <div className="rail-empty"><span className="empty-orbit"><Utensils size={18} /></span><strong>Your cart is weightless</strong><p>Ask Genie to add something wonderful.</p><button className="text-button" onClick={() => setPage('explore')}>Explore dishes <ChevronRight size={14} /></button></div>}</aside>
}

function ExplorePage({ setPage, onCart }: { setPage: (page: Page) => void; onCart: (dish: Dish) => Promise<void> }) {
  const [restaurants, setRestaurants] = useState<Restaurant[]>(demoRestaurants)
  const [selected, setSelected] = useState<Restaurant | null>(null)
  const [dishes, setDishes] = useState<Dish[]>([])
  const [filter, setFilter] = useState('All orbit')
  const [query, setQuery] = useState('')
  useEffect(() => { api.restaurants().then(setRestaurants).catch(() => setRestaurants([])) }, [])
  const filtered = restaurants.filter((restaurant) => `${restaurant.name} ${restaurant.cuisine}`.toLowerCase().includes(query.toLowerCase()) && (filter === 'All orbit' || restaurant.cuisine.toLowerCase().includes(filter.toLowerCase())))
  const openRestaurant = async (restaurant: Restaurant) => { setSelected(restaurant); try { const result = await api.menu(restaurant.id); setDishes(result.dishes) } catch { setDishes([]) } }
  return <main className="app-page"><PageHeader eyebrow="Explore · places with a pulse" title={<>Find your<br /><em>next favourite.</em></>} subtitle="Restaurants, dishes and small reasons to leave the usual behind." action={<div className="search-box"><Search size={17} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search restaurants" /></div>} /><div className="filter-row">{['All orbit', 'South Indian', 'Asian', 'Desserts'].map((item) => <button className={filter === item ? 'selected' : ''} key={item} onClick={() => setFilter(item)}>{item}</button>)}<span className="filter-note"><MapPin size={14} /> Bengaluru · <button>change</button></span></div><div className="restaurant-grid">{filtered.map((restaurant, index) => <motion.button initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: index * .06 }} className="restaurant-card" key={restaurant.id} onClick={() => void openRestaurant(restaurant)}><div className={`food-art food-art-${index % 3}`}><img src={["https://images.unsplash.com/photo-1601050690117-94f5f6fa8bd7?auto=format&fit=crop&w=900&q=85", "https://images.unsplash.com/photo-1563379926898-05f4575a45d8?auto=format&fit=crop&w=900&q=85", "https://images.unsplash.com/photo-1551024506-0bccd828d307?auto=format&fit=crop&w=900&q=85"][index % 3]} alt={restaurant.cuisine} /><small>{restaurant.cuisine}</small></div><div className="restaurant-info"><div className="card-meta"><span><Star size={13} fill="currentColor" /> {restaurant.rating}</span><span><Clock3 size={13} /> {restaurant.eta.eta_minutes ?? '—'} min</span></div><h3>{restaurant.name}</h3><p>{restaurant.description}</p><div className="card-bottom"><span>{'₹'.repeat(Math.min(restaurant.price_band, 3))} · {restaurant.safe_dish_count ?? 0} safe dishes</span><ArrowUpRight size={16} /></div></div></motion.button>)}</div><AnimatePresence>{selected && <MenuSheet restaurant={selected} dishes={dishes} onClose={() => setSelected(null)} onAdd={onCart} />}</AnimatePresence></main>
}

function MenuSheet({ restaurant, dishes, onClose, onAdd }: { restaurant: Restaurant; dishes: Dish[]; onClose: () => void; onAdd: (dish: Dish) => Promise<void> }) {
  return <motion.div className="sheet-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}><motion.section className="menu-sheet" initial={{ y: 50 }} animate={{ y: 0 }} exit={{ y: 50 }} onClick={(e) => e.stopPropagation()}><div className="sheet-head"><div><span className="eyebrow">{restaurant.cuisine} · {restaurant.eta.eta_minutes} min away</span><h2>{restaurant.name}</h2></div><button className="icon-button" onClick={onClose}><X size={18} /></button></div><div className="dish-list">{dishes.length ? dishes.map((dish) => <DishRow dish={dish} key={dish.id} onAdd={onAdd} />) : <div className="inline-empty"><Utensils size={18} /> Connect your Twiggy account to load this menu.</div>}</div></motion.section></motion.div>
}

function DishRow({ dish, onAdd }: { dish: Dish; onAdd: (dish: Dish) => Promise<void> }) { const [added, setAdded] = useState(false); return <div className="dish-row"><div className="dish-orb"><span>{dish.veg_type === 'veg' ? <Leaf size={17} /> : <Utensils size={17} />}</span></div><div className="dish-copy"><strong>{dish.name}</strong><span>₹{dish.price_inr} · spice {dish.spice_level}/5 {dish.allergens.length ? `· ${dish.allergens.join(', ')}` : ''}</span></div><button className="add-button" disabled={!dish.allowed_for_user || added} onClick={() => { setAdded(true); void onAdd(dish) }}>{added ? 'Added' : dish.allowed_for_user ? <><Plus size={15} /> Add</> : 'Not for you'}</button></div> }

function ProfilePage() {
  const [profile, setProfile] = useState<Profile | null>(null); const [error, setError] = useState(''); const [saved, setSaved] = useState(false)
  useEffect(() => { api.profile().then(setProfile).catch((err) => setError(err instanceof Error ? err.message : 'Profile could not be loaded.')) }, [])
  if (!profile) return <main className="app-page narrow-page"><PageHeader eyebrow="My profile" title={<>Your profile<br /><em>is unavailable.</em></>} subtitle={error || 'Loading your authenticated profile…'} /><div className="empty-state panel"><CircleUserRound size={30} /><h2>{error ? 'Could not load profile' : 'Loading profile'}</h2><p>{error || 'Please wait a moment.'}</p></div></main>
  const update = (key: keyof Profile, value: string | number | string[]) => setProfile((current) => current ? { ...current, [key]: value } : current)
  const save = async () => { try { await api.updateProfile(profile); setSaved(true); setError(''); setTimeout(() => setSaved(false), 2000) } catch (err) { setError(err instanceof Error ? err.message : 'Profile could not be saved.') } }
  return <main className="app-page narrow-page"><PageHeader eyebrow="My profile · the useful details" title={<>Make the orbit<br /><em>feel like yours.</em></>} subtitle="Genie uses these preferences to keep every recommendation thoughtful." /><section className="profile-grid"><div className="profile-portrait"><div className="portrait-orbit"><div className="portrait-face">TG</div></div><span>your personal gravity</span><strong>Curious eater</strong><p>Preferences stay close to home and only travel where you ask them to.</p></div><div className="profile-form panel"><label>Diet preference<select value={profile.diet} onChange={(e) => update('diet', e.target.value)}><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label><label>City<select value={profile.city} onChange={(e) => update('city', e.target.value)}>{['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'].map((city) => <option key={city}>{city}</option>)}</select></label><label>Delivery note<input value={profile.address_line ?? ''} onChange={(e) => update('address_line', e.target.value)} /></label><label>Default budget <span className="input-suffix">₹ <input type="number" value={profile.default_budget_inr ?? 500} onChange={(e) => update('default_budget_inr', Number(e.target.value))} /></span></label><div className="allergen-field"><span>Allergens to avoid</span><div className="chip-list">{['peanut', 'dairy', 'gluten', 'soy'].map((item) => <button key={item} className={profile.allergens.includes(item) ? 'active' : ''} onClick={() => update('allergens', profile.allergens.includes(item) ? profile.allergens.filter((allergen) => allergen !== item) : [...profile.allergens, item])}>{profile.allergens.includes(item) && '✓ '}{item}</button>)}</div></div><button className="primary-button" onClick={() => void save()}>{saved ? 'Preferences saved' : 'Save preferences'} <ArrowUpRight size={15} /></button></div></section></main>
}

function OrdersPage() { const [orders, setOrders] = useState<Order[]>([]); const [error, setError] = useState(''); useEffect(() => { api.orders().then(setOrders).catch((err) => setError(err instanceof Error ? err.message : 'Orders could not be loaded.')) }, []); const order = orders[0]; return <main className="app-page narrow-page"><PageHeader eyebrow="My orders · little milestones" title={<>Good things<br /><em>are in motion.</em></>} subtitle={error || "A quiet place to see where dinner is in the universe."} />{order ? <section className="order-layout"><div className="order-main panel"><div className="order-top"><div><span className="eyebrow">Order {order.id}</span><h2>{order.restaurant_name}</h2><p>Placed {new Date(order.placed_at).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}</p></div><span className="status-pill"><i /> {order.status.replaceAll('_', ' ')}</span></div><div className="delivery-visual"><div className="delivery-line"><span className="delivery-progress" /></div>{['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'].map((status, i) => <div className={`delivery-step ${i <= 3 ? 'complete' : ''}`} key={status}><span>{i <= 3 ? '✓' : i + 1}</span><small>{status.replaceAll('_', ' ')}</small></div>)}</div><div className="order-items">{order.items.map((item) => <div key={item.dish_name}><span>{item.quantity} ×</span><strong>{item.dish_name}</strong><b>₹{item.line_total_inr}</b></div>)}</div><div className="order-total"><span>Total paid</span><strong>₹{order.total_inr}</strong></div></div><aside className="eta-card"><span className="eta-kicker"><Zap size={14} /> arriving soon</span><strong>{order.eta_minutes ?? 12}<small> min</small></strong><p>Your order is out in the city, following the quickest delicious route.</p><div className="eta-map"><span className="map-dot dot-home" /><span className="map-route" /><span className="map-dot dot-food">✦</span></div></aside></section> : <div className="empty-state panel"><PackageCheck size={30} /><h2>{error ? 'Could not load orders' : 'No orders in orbit yet'}</h2><p>{error || 'When you place your first order, it will show up here.'}</p></div>}</main> }

function CartPage({ cart, setCart, setPage }: { cart: Cart | null; setCart: (cart: Cart) => void; setPage: (page: Page) => void }) { const [preview, setPreview] = useState<{ confirmation_id: string; total_inr: number; preview: string; requires_high_value_ack: boolean } | null>(null); const [notice, setNotice] = useState(''); const change = async (dishId: string, quantity: number) => { try { const next = quantity ? await api.updateCart(dishId, quantity) : await api.removeFromCart(dishId); setCart(next) } catch (err) { setNotice(err instanceof Error ? err.message : 'Your cart could not be updated.') } }; const review = async () => { try { setPreview(await api.previewOrder()) } catch (err) { setNotice(err instanceof Error ? err.message : 'Order preview could not be created.') } }; const place = async () => { if (!preview) return; try { await api.placeOrder(preview.confirmation_id, preview.requires_high_value_ack); setNotice('Order placed — watch it move in My orders.'); setPreview(null) } catch (err) { setNotice(err instanceof Error ? err.message : 'The order could not be placed.') } }; return <main className="app-page narrow-page"><PageHeader eyebrow="My cart · last beautiful decision" title={<>The almost<br /><em>there moment.</em></>} subtitle="Check the little details, then let dinner leave the orbit." action={<button className="soft-button" onClick={() => setPage('explore')}><Plus size={16} /> Add something</button>} />{notice && <div className="notice"><Sparkles size={15} /> {notice}<button className="icon-button" onClick={() => setNotice('')}><X size={14} /></button></div>}<section className="cart-layout"><div className="cart-items panel">{cart?.items.length ? cart.items.map((item) => <div className="cart-item" key={item.dish_id}><div className="cart-food">◒</div><div className="cart-item-copy"><strong>{item.name}</strong><span>{item.allergens.length ? item.allergens.join(', ') : 'no listed allergens'} · ₹{item.unit_price_inr} each</span></div><div className="quantity"><button onClick={() => void change(item.dish_id, Math.max(1, item.quantity - 1))}><Minus size={14} /></button><b>{item.quantity}</b><button onClick={() => void change(item.dish_id, item.quantity + 1)}><Plus size={14} /></button></div><strong className="line-price">₹{item.line_total_inr}</strong><button className="remove-button" onClick={() => void change(item.dish_id, 0)}><X size={15} /></button></div>) : <div className="empty-state"><span className="empty-orbit"><ShoppingBag size={20} /></span><h2>Your cart is empty</h2><p>There’s plenty of universe left to explore.</p><button className="text-button" onClick={() => setPage('explore')}>Find a dish <ChevronRight size={14} /></button></div>}</div>{cart?.items.length ? <aside className="checkout-card panel"><div className="checkout-head"><span>Order summary</span><span className="safe-badge"><Leaf size={13} /> safety checked</span></div><div className="summary-row"><span>Subtotal</span><b>₹{cart.subtotal_inr}</b></div><div className="summary-row"><span>Delivery</span><b>{cart.delivery_fee_inr ? `₹${cart.delivery_fee_inr}` : 'Free'}</b></div><div className="summary-divider" /><div className="summary-row grand"><span>Total</span><b>₹{cart.total_inr}</b></div><button className="primary-button full" onClick={() => void review()}>Preview order <ArrowUpRight size={15} /></button><small className="checkout-note">You’ll confirm the final order before anything is placed.</small></aside> : null}</section>{preview && <div className="confirmation-banner"><div><span className="eyebrow">Preview ready</span><strong>{preview.preview}</strong></div><button className="primary-button" onClick={() => void place()}>Place order <ArrowUpRight size={15} /></button><button className="icon-button" onClick={() => setPreview(null)}><X size={16} /></button></div>}</main> }

function AuthDialog({ onClose, onSuccess }: { onClose: () => void; onSuccess: () => void }) {
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [diet, setDiet] = useState('veg')
  const [city, setCity] = useState('Bengaluru')
  const [budget, setBudget] = useState(500)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault(); setError(''); setBusy(true)
    try { const result = mode === 'login' ? await api.login(email, password) : await api.signup(email, password, { diet, city, allergens: [], budget }); setToken(result.token); onSuccess() }
    catch (err) { setError(err instanceof Error ? err.message : 'We could not sign you in. Please try again.') }
    finally { setBusy(false) }
  }
  return <div className="auth-backdrop" role="presentation" onClick={onClose}><motion.section className="auth-dialog" initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} onClick={(event) => event.stopPropagation()} role="dialog" aria-modal="true" aria-labelledby="auth-title"><button className="icon-button auth-close" onClick={onClose} aria-label="Close authentication dialog"><X size={18} /></button><div className="auth-brand"><Logo /><span>Good food starts with a good hello.</span></div><div className="auth-tabs"><button className={mode === 'login' ? 'active' : ''} onClick={() => setMode('login')}>Log in</button><button className={mode === 'signup' ? 'active' : ''} onClick={() => setMode('signup')}>Create account</button></div><form onSubmit={submit}><h2 id="auth-title">{mode === 'login' ? 'Welcome back.' : 'Make room for good things.'}</h2><p>{mode === 'login' ? 'Pick up where your appetite left off.' : 'A few details help Genie make better recommendations.'}</p><label>Email address<input type="email" value={email} onChange={(event) => setEmail(event.target.value)} placeholder="you@example.com" required autoComplete="email" /></label><label>Password<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} placeholder="At least 8 characters" minLength={8} required autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>{mode === 'signup' && <div className="auth-extra"><label>Diet<select value={diet} onChange={(event) => setDiet(event.target.value)}><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label><label>City<select value={city} onChange={(event) => setCity(event.target.value)}>{['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'].map((item) => <option key={item}>{item}</option>)}</select></label><label>Usual budget<input type="number" min="0" value={budget} onChange={(event) => setBudget(Number(event.target.value))} /></label></div>}{error && <div className="auth-error" role="alert">{error}</div>}<button className="primary-button auth-submit" disabled={busy}>{busy ? 'Finding your place…' : mode === 'login' ? 'Log in' : 'Create account'} <ArrowUpRight size={15} /></button></form></motion.section></div>
}

function Shell({ page, setPage, children, cart, onAuth }: { page: Page; setPage: (page: Page) => void; children: ReactNode; cart: Cart | null; onAuth: () => void }) { return <div className="shell"><header className="topbar"><button className="brand-button" onClick={() => setPage('home')}><Logo compact /></button><nav className="main-nav" aria-label="Main navigation">{(['genie', 'explore', 'orders'] as const).map((item) => <button className={page === item ? 'active' : ''} key={item} onClick={() => setPage(item)}><Icon page={item} /> {destinationMeta[item].label}</button>)}</nav><div className="top-actions"><button className="top-cart" onClick={() => setPage('cart')}><ShoppingBag size={17} /><span>{cart?.items.length ?? 0}</span></button><button className="profile-button" onClick={() => getToken() ? setPage('profile') : onAuth()}><span className="avatar-small">A</span><ChevronDown size={14} /></button></div></header>{children}<footer className="app-footer"><Logo compact /><span>made for the beautifully hungry</span><span>·</span><span>twiggy genie © 2026</span></footer></div> }

export default function App() { const [page, setPage] = useState<Page>('home'); const [cart, setCart] = useState<Cart | null>(null); const [authOpen, setAuthOpen] = useState(false); const protectedPages = new Set<Page>(['genie', 'profile', 'orders', 'cart']); const navigate = (next: Page) => { if (protectedPages.has(next) && !getToken()) { setAuthOpen(true); return } setPage(next) }; useEffect(() => { if (getToken()) api.cart().then(setCart).catch(() => setCart(null)) }, []); const addToCart = async (dish: Dish) => { setCart(await api.addToCart(dish.id, 1)) }; const pageContent = page === 'home' ? <OrbitalHome onOpen={navigate} onAuth={() => setAuthOpen(true)} /> : page === 'genie' ? <GeniePage cart={cart} setPage={navigate} onAuth={() => setAuthOpen(true)} /> : page === 'explore' ? <ExplorePage setPage={navigate} onCart={addToCart} /> : page === 'profile' ? <ProfilePage /> : page === 'orders' ? <OrdersPage /> : <CartPage cart={cart} setCart={setCart} setPage={navigate} />; return <div className="app"><Ambient />{page === 'home' ? pageContent : <Shell page={page} setPage={navigate} cart={cart} onAuth={() => setAuthOpen(true)}>{pageContent}</Shell>}{authOpen && <AuthDialog onClose={() => setAuthOpen(false)} onSuccess={() => { setAuthOpen(false); setPage('profile') }} />}</div> }
