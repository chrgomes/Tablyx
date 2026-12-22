import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { ModifierGroup, Product } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents, toDollars } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

interface ModRow { id?: string; name: string; price: number | null; is_default: boolean; is_active: boolean; product_id?: string | null; }
interface GroupForm { id?: string; name: string; display_name: string; min_select: number; max_select: number | null; unlimited: boolean; is_active: boolean; modifiers: ModRow[]; }

@Component({
  selector: 'app-modifiers',
  imports: [FormsModule, Modal, MoneyPipe],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Modifier groups</h1>
      <button class="btn btn-primary" (click)="edit()"><i class="bi bi-plus-lg me-1"></i>New group</button>
    </div>
    <p class="text-secondary small">Options staff choose when adding a product, such as doneness, sides, add-ons or milk.
      Set a minimum of 1 to make a choice required.</p>
    <p class="text-secondary small"><i class="bi bi-cup-hot me-1"></i><strong>Meal deals:</strong> make a product such as
      "Coffee &amp; muffin" with groups like "Pick a drink" and "Pick a pastry", and set <em>Makes</em> on each choice to
      the item it is. The deal is billed as one line at its price; the kitchen, cup labels and stock get each item.
      Options in a group after a choice (such as milk) go with that item.</p>
    <div class="row g-3">
      @for (g of groups(); track g.id) {
        <div class="col-md-6 col-xl-4">
          <div class="card h-100" role="button" (click)="edit(g)">
            <div class="card-body">
              <div class="d-flex"><h2 class="h6 me-auto">{{ g.name }}</h2>
                <span class="badge" [class]="g.min_select > 0 ? 'text-bg-warning' : 'text-bg-light'">{{ rule(g) }}</span></div>
              <ul class="list-unstyled small mb-0">
                @for (m of g.modifiers; track m.id) {
                  <li class="d-flex" [class.text-secondary]="!m.is_active"><span class="me-auto">{{ m.name }}
                    @if (m.product_id) { <span class="badge text-bg-light" title="Meal deal choice">makes {{ productName(m.product_id) }}</span> }</span>
                    @if (m.price_delta_cents) { <span>{{ m.price_delta_cents > 0 ? '+' : '' }}{{ m.price_delta_cents | money }}</span> }</li>
                }
              </ul>
            </div>
          </div>
        </div>
      } @empty { <div class="col-12 text-secondary">No modifier groups yet</div> }
    </div>

    @if (f) {
      <app-modal [title]="f.id ? 'Edit modifier group' : 'New modifier group'" size="lg" (closed)="f = null">
        <form id="gf" (ngSubmit)="save()">
          <div class="row g-3 mb-3">
            <div class="col-md-6"><label class="form-label" for="g1">Name</label><input id="g1" class="form-control" name="name" [(ngModel)]="f.name" required placeholder="e.g. Doneness"></div>
            <div class="col-md-6"><label class="form-label" for="g2">Prompt shown to staff</label><input id="g2" class="form-control" name="dn" [(ngModel)]="f.display_name" placeholder="e.g. How would you like it cooked?"></div>
            <div class="col-md-3"><label class="form-label" for="g3">Minimum</label><input id="g3" class="form-control" type="number" min="0" max="50" name="min" [(ngModel)]="f.min_select"></div>
            <div class="col-md-3"><label class="form-label" for="g4">Maximum</label><input id="g4" class="form-control" type="number" min="1" max="50" name="max" [(ngModel)]="f.max_select" [disabled]="f.unlimited"></div>
            <div class="col-md-3 d-flex align-items-end"><div class="form-check"><input id="g5" class="form-check-input" type="checkbox" name="unl" [(ngModel)]="f.unlimited"><label class="form-check-label" for="g5">No maximum</label></div></div>
            <div class="col-md-3 d-flex align-items-end"><div class="form-check"><input id="g6" class="form-check-input" type="checkbox" name="act" [(ngModel)]="f.is_active"><label class="form-check-label" for="g6">Active</label></div></div>
          </div>
          <table class="table table-sm align-middle">
            <thead><tr><th>Option</th><th style="width:9rem">Price change ($)</th><th style="width:11rem">Makes (meal deals)</th><th>Active</th><th></th></tr></thead>
            <tbody>@for (m of f.modifiers; track $index; let i = $index) {
              <tr><td><input class="form-control form-control-sm" [name]="'mn' + i" [(ngModel)]="m.name" required [attr.data-test]="'mod-name-' + i" aria-label="Option"></td>
                <td><input class="form-control form-control-sm" type="number" step="0.01" [name]="'mp' + i" [(ngModel)]="m.price" [attr.data-test]="'mod-price-' + i" aria-label="Price change"></td>
                <td><select class="form-select form-select-sm" [name]="'mk' + i" [(ngModel)]="m.product_id" [attr.data-test]="'makes-' + i" aria-label="Item this choice makes">
                  <option [ngValue]="null">—</option>
                  @for (p of products(); track p.id) { <option [ngValue]="p.id">{{ p.name }}</option> }</select></td>
                <td><input class="form-check-input" type="checkbox" [name]="'ma' + i" [(ngModel)]="m.is_active"></td>
                <td class="text-nowrap">
                  <button type="button" class="btn btn-sm btn-link" [disabled]="i === 0" (click)="swap(i, i - 1)" aria-label="Up"><i class="bi bi-arrow-up"></i></button>
                  <button type="button" class="btn btn-sm btn-link text-danger" (click)="f.modifiers.splice(i, 1)" aria-label="Remove"><i class="bi bi-trash"></i></button></td></tr>
            }</tbody>
          </table>
          <button type="button" class="btn btn-sm btn-outline-primary" (click)="f.modifiers.push({ name: '', price: null, is_default: false, is_active: true, product_id: null })"><i class="bi bi-plus-lg"></i> Add option</button>
        </form>
        <div footer>
          @if (f.id) { <button class="btn btn-outline-danger me-auto" (click)="remove()">Delete</button> }
          <button class="btn btn-secondary" (click)="f = null">Cancel</button><button class="btn btn-primary" form="gf">Save</button></div>
      </app-modal>
    }`,
})
export class ModifiersPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  groups = signal<ModifierGroup[]>([]);
  products = signal<Product[]>([]);
  f: GroupForm | null = null;

  ngOnInit() { this.load(); }
  async load() {
    try {
      const rid = this.ctx.restaurant()?.id;
      const [groups, products] = await Promise.all([this.api.get<ModifierGroup[]>('/modifier-groups', { restaurant_id: rid }),
        this.api.get<Product[]>('/products', { restaurant_id: rid })]);
      this.groups.set(groups);
      this.products.set(products.filter((p) => p.is_active).sort((a, b) => a.name.localeCompare(b.name)));
    }
    catch (e) { this.toasts.error(e); }
  }
  rule(g: ModifierGroup) {
    if (g.min_select > 0) return g.max_select === g.min_select ? `choose ${g.min_select}` : `choose ${g.min_select}${g.max_select ? '–' + g.max_select : '+'}`;
    return g.max_select ? `optional, up to ${g.max_select}` : 'optional';
  }
  edit(g?: ModifierGroup) {
    this.f = g ? { id: g.id, name: g.name, display_name: g.display_name ?? '', min_select: g.min_select, max_select: g.max_select, unlimited: g.max_select === null,
      is_active: g.is_active, modifiers: g.modifiers.map((m) => ({ id: m.id, name: m.name, price: toDollars(m.price_delta_cents), is_default: m.is_default, is_active: m.is_active, product_id: m.product_id ?? null })) }
      : { name: '', display_name: '', min_select: 0, max_select: 1, unlimited: false, is_active: true, modifiers: [{ name: '', price: null, is_default: false, is_active: true, product_id: null }] };
  }
  productName(id: string) { return this.products().find((p) => p.id === id)?.name ?? 'an item'; }
  swap(a: number, b: number) { const m = this.f!.modifiers; [m[a], m[b]] = [m[b], m[a]]; }
  async save() {
    const f = this.f; if (!f) return;
    const modifiers = f.modifiers.map((m) => ({ ...(m.id ? { id: m.id } : {}), name: m.name, price_delta_cents: toCents(m.price), is_default: m.is_default, is_active: m.is_active,
      product_id: m.product_id ?? null }));
    const base = { name: f.name, display_name: f.display_name.trim() || null, min_select: f.min_select, is_active: f.is_active, modifiers };
    try {
      if (f.id) await this.api.patch(`/modifier-groups/${f.id}`, { ...base, ...(f.unlimited ? { unlimited: true } : { max_select: f.max_select }) });
      else await this.api.post('/modifier-groups', { ...base, max_select: f.unlimited ? null : f.max_select, restaurant_id: this.ctx.restaurant()?.id });
      this.f = null; await this.load();
    } catch (e) { this.toasts.error(e); }
  }
  async remove() {
    if (!this.f?.id || !confirm('Delete this modifier group? It is removed from all products.')) return;
    try { await this.api.delete(`/modifier-groups/${this.f.id}`); this.f = null; await this.load(); } catch (e) { this.toasts.error(e); }
  }
}
