import { DatePipe } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { PosProduct } from '../core/models';
import { ItemChoice, ProductDialog } from '../pos/product-dialog';
import { MoneyPipe } from '../shared/money';
import { Toasts } from '../shared/toast';
import { PortalStore } from './portal-api';
import { zonedText } from '../core/zoned';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/** The restaurant's online menu and cart. */
@Component({
  selector: 'app-portal-menu',
  imports: [ProductDialog, MoneyPipe, RouterLink, DatePipe, FormsModule],
  template: `
    @let s = p.store()!;
    @if (s.hero_image_url) { <div class="hero" [style.background-image]="'url(' + s.hero_image_url + ')'"></div> }
    <div class="container-xl py-3">
      <div class="row g-4">
        <div class="col-lg-8">
          <h1 class="h3 mb-1">{{ s.name }}</h1>
          @if (s.description) { <p class="text-secondary mb-2">{{ s.description }}</p> }
          <div class="d-flex flex-wrap gap-2 align-items-center mb-3 small">
            @if (!s.accepting_orders) {
              <span class="badge text-bg-warning">Not taking orders right now@if (s.paused_until) { · back {{ s.paused_until | date: 'shortTime' }} }</span>
            } @else if (s.is_open) { <span class="badge text-bg-success">Open now</span> }
            @else if (s.stops_mode) { <span class="badge text-bg-secondary">@if (s.upcoming_stops?.length) { Closed · order for our next stop } @else { Closed }</span> }
            @else { <span class="badge text-bg-secondary">Closed · order ahead</span> }
            <span class="text-secondary"><i class="bi bi-clock me-1"></i>Ready in about {{ s.prep_minutes }} min</span>
            @if (!s.stops_mode) { <button class="btn btn-link btn-sm p-0" (click)="showHours.set(!showHours())">Hours</button> }
          </div>
          @if (s.stops_mode) {
            <div class="card mb-3 find-us" data-test="find-us">
              <div class="card-body">
                <div class="small text-uppercase text-secondary fw-semibold mb-1"><i class="bi bi-geo-alt-fill text-brand me-1"></i>Find us today</div>
                @if (s.current_stop; as c) {
                  <div class="fs-5 fw-semibold" data-test="current-stop">{{ c.place_name }}</div>
                  @if (c.address) { <div>{{ c.address }}</div> }
                  <div class="small text-secondary">Here until {{ at(c.ends_at, 'time') }}@if (c.notes) { · {{ c.notes }} }</div>
                  @if (c.address || c.place_name) { <a class="small" target="_blank" rel="noopener" [href]="mapLink(c.place_name, c.address)">Map</a> }
                } @else {
                  <div class="fw-semibold">We're not parked anywhere right now.</div>
                }
                @if (s.upcoming_stops?.length) {
                  <div class="small fw-semibold mt-3 mb-1">Coming up</div>
                  <ul class="list-unstyled small mb-0" data-test="upcoming-stops">
                    @for (u of s.upcoming_stops; track u.starts_at) {
                      <li class="mb-1"><span class="fw-semibold">{{ at(u.starts_at, 'day') }}, {{ at(u.starts_at, 'time') }}–{{ at(u.ends_at, 'time') }}</span> · {{ u.place_name }}@if (u.address) { <span class="text-secondary">, {{ u.address }}</span> }</li>
                    }
                  </ul>
                }
                @if (p.stops().length > 1) {
                  <label class="small fw-semibold mt-3 mb-1 d-block" for="order-for">Ordering for</label>
                  <select id="order-for" class="form-select form-select-sm" [ngModel]="p.stopId() ?? ''" (ngModelChange)="pickStop($event)" data-test="order-for">
                    <option value="">{{ s.current_stop ? 'Today, ' + s.current_stop.place_name : 'Our next stop' }}</option>
                    @for (u of p.stops(); track u.id) { @if (u.id !== s.current_stop?.id) {
                      <option [value]="u.id">{{ at(u.starts_at, 'day') }}, {{ u.place_name }}</option> } }
                  </select>
                  <div class="form-text">The menu, prices and pickup times are those of the stop you order for.</div>
                }
              </div>
            </div>
          }
          @if (showHours()) {
            <table class="table table-sm w-auto small mb-3"><tbody>
              @for (d of days; track $index) { <tr><td class="pe-4">{{ d }}</td><td>{{ hoursFor($index) }}</td></tr> }
            </tbody></table>
          }
          @if (s.pickup_enabled && s.delivery_enabled) {
            <div class="btn-group mb-3" role="group" aria-label="Pickup or delivery">
              <button class="btn" [class]="p.fulfillment() === 'pickup' ? 'btn-brand' : 'btn-outline-secondary'" (click)="p.setFulfillment('pickup')" data-test="mode-pickup"><i class="bi bi-bag me-1"></i>Pickup</button>
              <button class="btn" [class]="p.fulfillment() === 'delivery' ? 'btn-brand' : 'btn-outline-secondary'" (click)="p.setFulfillment('delivery')" data-test="mode-delivery"><i class="bi bi-truck me-1"></i>Delivery</button>
            </div>
            @if (p.fulfillment() === 'delivery') {
              <p class="small text-secondary">Delivery {{ s.delivery_fee_cents ? (s.delivery_fee_cents | money) : 'free' }}@if (s.delivery_min_subtotal_cents) { · minimum order {{ s.delivery_min_subtotal_cents | money }} } · about {{ s.prep_minutes + s.delivery_minutes }} min</p>
            }
          }
          <div class="cats sticky-top bg-body py-2 mb-2 d-flex gap-2 overflow-auto">
            @for (c of categories(); track c.id) {
              <a class="btn btn-sm btn-outline-secondary text-nowrap" [href]="'#cat-' + c.id" (click)="jump($event, c.id)">{{ c.name }}</a>
            }
          </div>
          @for (c of categories(); track c.id) {
            <section class="mb-4" [id]="'cat-' + c.id">
              <h2 class="h5 border-bottom pb-1">{{ c.name }}</h2>
              <div class="row g-3">
                @for (pid of c.product_ids; track pid) {
                  @if (p.products().get(pid); as prod) {
                    <div class="col-md-6">
                      <button class="card h-100 w-100 text-start product" (click)="choose(prod)" [attr.data-test]="'product-' + prod.name">
                        <div class="card-body d-flex gap-3">
                          <div class="flex-grow-1">
                            <div class="fw-semibold">{{ prod.name }}</div>
                            @if (prod.description) { <div class="small text-secondary clamp">{{ prod.description }}</div> }
                            <div class="mt-1">{{ fromPrice(prod) | money }}@if (prod.variants.length > 1) { <span class="small text-secondary"> +</span> }</div>
                            @if (prod.dietary_tags.length) { <div class="small text-success">{{ prod.dietary_tags.join(' · ') }}</div> }
                          </div>
                          @if (prod.image_url) { <img [src]="prod.image_url" alt="" class="thumb"> }
                        </div>
                      </button>
                    </div>
                  }
                }
              </div>
            </section>
          } @empty { <p class="text-secondary">The menu is empty.</p> }
        </div>

        <div class="col-lg-4">
          <div class="card cart sticky-lg-top shadow-sm">
            <div class="card-header fw-semibold"><i class="bi bi-basket me-1"></i>Your order</div>
            <ul class="list-group list-group-flush">
              @for (i of p.cart(); track i.key) {
                <li class="list-group-item d-flex gap-2" data-test="cart-line">
                  <div class="flex-grow-1"><div class="fw-semibold">{{ i.name }}</div>
                    @if (i.detail) { <div class="small text-secondary">{{ i.detail }}</div> }
                    <div class="btn-group btn-group-sm mt-1">
                      <button class="btn btn-outline-secondary" (click)="p.setQty(i.key, i.quantity - 1)" aria-label="Less"><i class="bi" [class]="i.quantity === 1 ? 'bi-trash' : 'bi-dash'"></i></button>
                      <span class="btn btn-outline-secondary disabled">{{ i.quantity }}</span>
                      <button class="btn btn-outline-secondary" (click)="p.setQty(i.key, i.quantity + 1)" aria-label="More"><i class="bi bi-plus"></i></button></div></div>
                  <div class="text-nowrap">{{ i.unit_cents * i.quantity | money }}</div>
                </li>
              } @empty { <li class="list-group-item text-secondary small">Add items from the menu.</li> }
            </ul>
            @if (p.count()) {
              <div class="card-body">
                <div class="d-flex mb-2"><span class="me-auto">Subtotal</span><span>{{ p.subtotal() | money }}</span></div>
                <p class="small text-secondary">Taxes@if (p.fulfillment() === 'delivery') {, delivery fee} and any tip are added at checkout.</p>
                <a class="btn btn-brand btn-lg w-100" [class.disabled]="!s.accepting_orders" [routerLink]="['/order', s.slug, 'checkout']" data-test="go-checkout">Checkout</a>
              </div>
            }
          </div>
        </div>
      </div>
    </div>
    @if (p.count()) {
      <div class="d-lg-none fixed-bottom p-2 bg-body border-top">
        <a class="btn btn-brand btn-lg w-100" [routerLink]="['/order', s.slug, 'checkout']">View order · {{ p.count() }} · {{ p.subtotal() | money }}</a>
      </div>
    }
    @if (selected(); as prod) {
      <app-product-dialog [product]="prod" [modGroups]="groupsFor(prod)" addLabel="Add to order" (added)="add($event)" (cancel)="selected.set(null)" />
    }`,
  styles: `.hero { height: 200px; background-size: cover; background-position: center; }
    .product { border: 1px solid var(--bs-border-color); } .product:hover { border-color: var(--brand); }
    .thumb { width: 88px; height: 88px; object-fit: cover; border-radius: 8px; }
    .clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .find-us { border-left: 4px solid var(--brand); }
    .cats { top: 56px; z-index: 10; } .cart { top: 72px; } :host { display: block; padding-bottom: 72px; }`,
})
export class PortalMenu {
  p = inject(PortalStore);
  private toasts = inject(Toasts);
  private router = inject(Router);
  selected = signal<PosProduct | null>(null);
  showHours = signal(false);
  days = DAYS;
  categories = computed(() => (this.p.menu()?.menus ?? []).flatMap((m) => m.categories).filter((c) => c.product_ids.some((id) => this.p.products().has(id))));

  hoursFor(d: number) {
    const w = this.p.store()!.hours[String(d)] ?? [];
    return w.length ? w.map(([a, b]) => `${a}–${b}`).join(', ') : 'Closed';
  }
  /** Stop times in the truck's own time zone, wherever the customer's phone is set. */
  at(iso: string, part: 'day' | 'time') {
    return zonedText(iso, this.p.store()!.timezone, part === 'day' ? { weekday: 'short', month: 'short', day: 'numeric' } : { hour: 'numeric', minute: '2-digit' });
  }
  mapLink(place: string, address: string | null) {
    return 'https://www.openstreetmap.org/search?query=' + encodeURIComponent([place, address].filter(Boolean).join(', '));
  }
  fromPrice(prod: PosProduct) { return prod.variants.length ? Math.min(...prod.variants.map((v) => v.price_cents)) : prod.price_cents; }
  groupsFor(prod: PosProduct) { return prod.modifier_group_ids.map((id) => this.p.groups().get(id)).filter((g) => !!g); }

  choose(prod: PosProduct) {
    if (!prod.variants.length && !prod.modifier_group_ids.length) { this.add({ product_id: prod.id, variant_id: null, quantity: 1, notes: null, modifiers: [] }); return; }
    this.selected.set(prod);
  }

  async pickStop(id: string) {
    try {
      const removed = await this.p.chooseStop(id || null);
      if (removed.length) this.toasts.show(`Not sold at that stop, removed from your order: ${removed.join(', ')}`, 'info', 6000);
    } catch (e) { this.toasts.error(e); }
  }

  add(choice: ItemChoice) {
    const line = this.p.line(choice);
    if (line) { this.p.add(line); this.toasts.success(`Added ${line.name}`); }
    this.selected.set(null);
  }

  jump(ev: Event, id: string) {
    ev.preventDefault();
    document.getElementById('cat-' + id)?.scrollIntoView({ behavior: 'smooth' });
  }
}
