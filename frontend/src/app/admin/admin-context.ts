import { Injectable, computed, inject, signal } from '@angular/core';
import { Api } from '../core/api';
import { Location, Restaurant, Role, TaxCategory } from '../core/models';

/** Reference data shared by back-office pages, plus the location being managed. */
@Injectable({ providedIn: 'root' })
export class AdminContext {
  private api = inject(Api).admin;
  readonly restaurants = signal<Restaurant[]>([]);
  readonly locations = signal<Location[]>([]);
  readonly taxCategories = signal<TaxCategory[]>([]);
  readonly roles = signal<Role[]>([]);
  readonly locationId = signal<string | null>(localStorage.getItem('admin.location'));
  readonly location = computed(() => this.locations().find((l) => l.id === this.locationId()) ?? this.locations()[0] ?? null);
  readonly restaurant = computed(() => {
    const loc = this.location();
    return this.restaurants().find((r) => r.id === loc?.restaurant_id) ?? this.restaurants()[0] ?? null;
  });
  private loaded: Promise<void> | null = null;

  load(force = false): Promise<void> {
    if (!this.loaded || force) {
      this.loaded = Promise.all([
        this.api.get<Restaurant[]>('/restaurants'), this.api.get<Location[]>('/locations'),
        this.api.get<TaxCategory[]>('/tax-categories'), this.api.get<Role[]>('/roles'),
      ]).then(([r, l, t, ro]) => {
        this.restaurants.set(r); this.locations.set(l); this.taxCategories.set(t); this.roles.set(ro);
      }).catch((e) => { this.loaded = null; throw e; });
    }
    return this.loaded;
  }

  selectLocation(id: string) { this.locationId.set(id); localStorage.setItem('admin.location', id); }
  locationName(id: string | null) { return this.locations().find((l) => l.id === id)?.name ?? '—'; }
  roleName(id: string) { return this.roles().find((r) => r.id === id)?.name ?? '—'; }
  reset() { this.loaded = null; this.restaurants.set([]); this.locations.set([]); }
}
