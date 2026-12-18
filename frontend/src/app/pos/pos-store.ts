import { Injectable, computed, inject, signal } from '@angular/core';
import { Api, ApiError } from '../core/api';
import { Order, PosMenu, PosModifierGroup, PosProduct } from '../core/models';

/** Terminal-side catalog cache and order helpers. The menu payload is cached locally so the
 *  terminal starts fast; it is always refreshed from the server on sign-in. */
@Injectable({ providedIn: 'root' })
export class PosStore {
  private api = inject(Api).pos;
  readonly menu = signal<PosMenu | null>(this.cached());
  readonly products = computed(() => new Map((this.menu()?.products ?? []).map((p) => [p.id, p])));
  readonly groups = computed(() => new Map((this.menu()?.modifier_groups ?? []).map((g) => [g.id, g])));
  readonly categories = computed(() => (this.menu()?.menus ?? []).flatMap((m) =>
    m.categories.map((c) => ({ ...c, label: (this.menu()?.menus.length ?? 0) > 1 ? `${m.name} · ${c.name}` : c.name }))));
  readonly quick = computed(() => (this.menu()?.products ?? []).filter((p) => p.is_quick_access));

  private cached(): PosMenu | null {
    try { return JSON.parse(localStorage.getItem('pos.menu') ?? 'null'); } catch { return null; }
  }

  async refreshMenu(): Promise<void> {
    const m = await this.api.get<PosMenu>('/pos/menu');
    this.menu.set(m);
    localStorage.setItem('pos.menu', JSON.stringify(m));
  }

  groupsFor(p: PosProduct): PosModifierGroup[] {
    return p.modifier_group_ids.map((id) => this.groups().get(id)).filter((g): g is PosModifierGroup => !!g);
  }

  needsChoices(p: PosProduct): boolean {
    return p.variants.length > 0 || this.groupsFor(p).length > 0;
  }

  newClientOrderId(): string { return crypto.randomUUID(); }
}

export function isApprovalError(e: unknown): e is ApiError {
  return e instanceof ApiError && (e.code === 'approval_required' || e.code === 'approval_invalid');
}

export type OrderAction = (approvalPin?: string) => Promise<Order>;
