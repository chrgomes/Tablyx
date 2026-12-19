import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { Menu, ModifierGroup, Product } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents, toDollars } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

const ALLERGENS = ['gluten', 'dairy', 'egg', 'peanut', 'tree nut', 'soy', 'fish', 'shellfish', 'sesame', 'mustard', 'sulphites'];
const DIETARY = ['vegetarian', 'vegan', 'gluten-free', 'halal', 'kosher', 'spicy'];

interface VariantRow { id?: string; name: string; price: number | null; is_default: boolean; is_active: boolean; }
interface OverrideRow { location_id: string; enabled: boolean; price: number | null; is_available: boolean; }
interface ProductForm {
  id?: string; name: string; short_name: string; description: string; sku: string; price: number | null; tax_category_id: string;
  color: string; image_url: string; is_active: boolean; is_quick_access: boolean; allergens: string[]; dietary_tags: string[];
  variants: VariantRow[]; modifier_group_ids: string[]; category_ids: string[]; overrides: OverrideRow[]; sales_class: string;
}

@Component({
  selector: 'app-products',
  imports: [FormsModule, Modal, MoneyPipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Products</h1>
      <input class="form-control w-auto" placeholder="Search name or SKU" [ngModel]="q()" (ngModelChange)="q.set($event)" name="q">
      <button class="btn btn-primary" (click)="edit()"><i class="bi bi-plus-lg me-1"></i>New product</button>
    </div>
    <div class="card"><div class="table-responsive">
      <table class="table table-hover align-middle mb-0">
        <thead><tr><th>Product</th><th>Categories</th><th>Tax</th><th class="text-end">Price</th><th></th></tr></thead>
        <tbody>
          @for (p of shown(); track p.id) {
            <tr role="button" (click)="edit(p)" [class.text-secondary]="!p.is_active">
              <td><span class="swatch me-2" [style.background]="p.color || '#dee2e6'"></span><span class="fw-semibold">{{ p.name }}</span>
                @if (p.sku) { <span class="small text-secondary ms-1">{{ p.sku }}</span> }
                @if (p.is_quick_access) { <i class="bi bi-lightning-fill text-warning ms-1" title="Quick access"></i> }
                @if (!p.is_active) { <span class="badge text-bg-secondary ms-1">Inactive</span> }</td>
              <td class="small">{{ catNames(p) }}</td>
              <td class="small">{{ taxName(p.tax_category_id) }}</td>
              <td class="text-end">@if (p.variants.length) { <span class="small text-secondary">{{ p.variants.length }} sizes from </span>{{ minVariant(p) | money }} }
                @else { {{ p.base_price_cents | money }} }</td>
              <td class="text-end small text-secondary">{{ p.modifier_group_ids.length ? p.modifier_group_ids.length + ' modifier groups' : '' }}</td>
            </tr>
          } @empty { <tr><td colspan="5" class="text-center text-secondary py-4">No products</td></tr> }
        </tbody>
      </table>
    </div></div>

    @if (f) {
      <app-modal [title]="f.id ? 'Edit product' : 'New product'" size="xl" (closed)="f = null">
        <form id="pf" (ngSubmit)="save()">
          <div class="row g-3">
            <div class="col-lg-7">
              <div class="row g-3">
                <div class="col-md-8"><label class="form-label" for="p1">Name</label><input id="p1" class="form-control" name="name" [(ngModel)]="f.name" required></div>
                <div class="col-md-4"><label class="form-label" for="p2">Button label</label><input id="p2" class="form-control" name="sn" [(ngModel)]="f.short_name" maxlength="40"></div>
                <div class="col-12"><label class="form-label" for="p3">Description</label><textarea id="p3" class="form-control" rows="2" name="desc" [(ngModel)]="f.description"></textarea></div>
                <div class="col-md-4"><label class="form-label" for="p4">Price ($)</label>
                  <input id="p4" class="form-control" type="number" step="0.01" min="0" name="price" [(ngModel)]="f.price" [disabled]="f.variants.length > 0">
                  @if (f.variants.length) { <div class="form-text">Set by sizes below</div> }</div>
                <div class="col-md-4"><label class="form-label" for="p5">Tax category</label>
                  <select id="p5" class="form-select" name="tax" [(ngModel)]="f.tax_category_id" required>
                    @for (c of ctx.taxCategories(); track c.id) { <option [value]="c.id">{{ c.name }}</option> }</select></div>
                <div class="col-md-4"><label class="form-label" for="p6">SKU</label><input id="p6" class="form-control" name="sku" [(ngModel)]="f.sku"></div>
                <div class="col-md-4"><label class="form-label" for="psc">Sales class</label>
                  <select id="psc" class="form-select" name="sales_class" [(ngModel)]="f.sales_class">
                    <option value="">Same as its category</option><option value="food">Food</option>
                    <option value="beverage">Beverage (non-alcoholic)</option><option value="alcohol">Alcohol</option><option value="other">Other</option>
                  </select></div>
                <div class="col-md-8"><label class="form-label" for="p7">Image URL (https)</label><input id="p7" class="form-control" name="img" [(ngModel)]="f.image_url" placeholder="https://…"></div>
                <div class="col-md-4"><label class="form-label" for="p8">Button colour</label><input id="p8" class="form-control form-control-color w-100" type="color" name="color" [(ngModel)]="f.color"></div>
                <div class="col-12 d-flex gap-4">
                  <div class="form-check"><input id="p9" class="form-check-input" type="checkbox" name="act" [(ngModel)]="f.is_active"><label class="form-check-label" for="p9">Active</label></div>
                  <div class="form-check"><input id="p10" class="form-check-input" type="checkbox" name="qa" [(ngModel)]="f.is_quick_access"><label class="form-check-label" for="p10">Quick-access button on POS</label></div>
                </div>
              </div>

              <h3 class="h6 mt-4 d-flex align-items-center">Sizes / variations
                <button type="button" class="btn btn-sm btn-outline-primary ms-auto" (click)="addVariant()"><i class="bi bi-plus-lg"></i> Add</button></h3>
              @if (f.variants.length) {
                <table class="table table-sm align-middle">
                  <thead><tr><th>Name</th><th style="width:8rem">Price ($)</th><th>Default</th><th>Active</th><th></th></tr></thead>
                  <tbody>@for (v of f.variants; track $index; let i = $index) {
                    <tr><td><input class="form-control form-control-sm" [name]="'vn' + i" [(ngModel)]="v.name" required></td>
                      <td><input class="form-control form-control-sm" type="number" step="0.01" min="0" [name]="'vp' + i" [(ngModel)]="v.price" required></td>
                      <td><input class="form-check-input" type="radio" name="vdef" [checked]="v.is_default" (change)="setDefault(i)"></td>
                      <td><input class="form-check-input" type="checkbox" [name]="'va' + i" [(ngModel)]="v.is_active"></td>
                      <td><button type="button" class="btn btn-sm btn-link text-danger" (click)="f.variants.splice(i, 1)" aria-label="Remove"><i class="bi bi-trash"></i></button></td></tr>
                  }</tbody>
                </table>
              } @else { <p class="small text-secondary">Single price. Add sizes for e.g. Small/Large.</p> }

              <h3 class="h6 mt-3">Allergens</h3>
              <div class="d-flex flex-wrap gap-1">@for (a of allergens; track a) {
                <button type="button" class="btn btn-sm" [class]="f.allergens.includes(a) ? 'btn-danger' : 'btn-outline-secondary'" (click)="toggle(f.allergens, a)">{{ a }}</button> }</div>
              <h3 class="h6 mt-3">Dietary</h3>
              <div class="d-flex flex-wrap gap-1">@for (a of dietary; track a) {
                <button type="button" class="btn btn-sm" [class]="f.dietary_tags.includes(a) ? 'btn-success' : 'btn-outline-secondary'" (click)="toggle(f.dietary_tags, a)">{{ a }}</button> }</div>
            </div>

            <div class="col-lg-5">
              <h3 class="h6">Modifier groups</h3>
              <div class="list-group mb-3">
                @for (g of groups(); track g.id) {
                  <label class="list-group-item d-flex gap-2"><input class="form-check-input m-0" type="checkbox" [checked]="f.modifier_group_ids.includes(g.id)" (change)="toggle(f.modifier_group_ids, g.id)">
                    <span class="me-auto">{{ g.name }}</span><span class="small text-secondary">{{ ruleText(g) }}</span></label>
                } @empty { <div class="list-group-item small text-secondary">No modifier groups yet</div> }
              </div>
              <h3 class="h6">Categories</h3>
              <div class="list-group mb-3">
                @for (c of allCats(); track c.id) {
                  <label class="list-group-item d-flex gap-2"><input class="form-check-input m-0" type="checkbox" [checked]="f.category_ids.includes(c.id)" (change)="toggle(f.category_ids, c.id)">
                    <span>{{ c.menu }} › {{ c.name }}</span></label>
                } @empty { <div class="list-group-item small text-secondary">No menu categories yet</div> }
              </div>
              <h3 class="h6">Location pricing & availability</h3>
              <table class="table table-sm align-middle">
                <tbody>@for (o of f.overrides; track o.location_id; let i = $index) {
                  <tr><td>{{ ctx.locationName(o.location_id) }}</td>
                    <td><div class="form-check form-switch m-0"><input class="form-check-input" type="checkbox" [name]="'oa' + i" [(ngModel)]="o.is_available" title="Available"></div></td>
                    <td style="width:8rem"><input class="form-control form-control-sm" type="number" step="0.01" min="0" [name]="'op' + i" [(ngModel)]="o.price"
                        [placeholder]="'Default'" [disabled]="f.variants.length > 0"></td></tr>
                }</tbody>
              </table>
            </div>
          </div>
        </form>
        <div footer>
          @if (f.id) { <button class="btn btn-outline-danger me-auto" (click)="remove()">Delete</button> }
          <button class="btn btn-secondary" (click)="f = null">Cancel</button><button class="btn btn-primary" form="pf" [disabled]="busy()">Save</button></div>
      </app-modal>
    }`,
  styles: `.swatch { display: inline-block; width: 12px; height: 12px; border-radius: 3px; vertical-align: middle; }`,
})
export class ProductsPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  allergens = ALLERGENS;
  dietary = DIETARY;
  products = signal<Product[]>([]);
  groups = signal<ModifierGroup[]>([]);
  menus = signal<Menu[]>([]);
  q = signal('');
  busy = signal(false);
  shown = computed(() => {
    const q = this.q().toLowerCase();
    return this.products().filter((p) => !q || p.name.toLowerCase().includes(q) || (p.sku ?? '').toLowerCase().includes(q));
  });
  allCats = computed(() => this.menus().flatMap((m) => m.categories.map((c) => ({ id: c.id, name: c.name, menu: m.name }))));
  f: ProductForm | null = null;

  ngOnInit() { this.load(); }

  async load() {
    const rid = this.ctx.restaurant()?.id;
    try {
      const [p, g, m] = await Promise.all([this.api.get<Product[]>('/products', { restaurant_id: rid }),
        this.api.get<ModifierGroup[]>('/modifier-groups', { restaurant_id: rid }), this.api.get<Menu[]>('/menus', { restaurant_id: rid })]);
      this.products.set(p); this.groups.set(g); this.menus.set(m);
    } catch (e) { this.toasts.error(e); }
  }

  taxName(id: string) { return this.ctx.taxCategories().find((c) => c.id === id)?.name ?? '—'; }
  catNames(p: Product) { return this.allCats().filter((c) => p.category_ids.includes(c.id)).map((c) => c.name).join(', ') || '—'; }
  minVariant(p: Product) { return Math.min(...p.variants.map((v) => v.price_cents)); }
  ruleText(g: ModifierGroup) { return g.min_select > 0 ? `required${g.max_select === 1 ? ', pick 1' : ''}` : g.max_select ? `up to ${g.max_select}` : 'optional'; }
  toggle(list: string[], v: string) { const i = list.indexOf(v); if (i >= 0) list.splice(i, 1); else list.push(v); }

  edit(p?: Product) {
    const overrides = this.ctx.locations().map((l) => {
      const o = p?.location_overrides.find((x) => x.location_id === l.id);
      return { location_id: l.id, enabled: !!o, price: toDollars(o?.price_cents ?? null), is_available: o?.is_available ?? true };
    });
    this.f = p ? {
      id: p.id, name: p.name, short_name: p.short_name ?? '', description: p.description ?? '', sku: p.sku ?? '', price: toDollars(p.base_price_cents),
      tax_category_id: p.tax_category_id, color: p.color ?? '#e9ecef', image_url: p.image_url ?? '', is_active: p.is_active,
      is_quick_access: p.is_quick_access, allergens: [...p.allergens], dietary_tags: [...p.dietary_tags],
      variants: p.variants.map((v) => ({ id: v.id, name: v.name, price: toDollars(v.price_cents), is_default: v.is_default, is_active: v.is_active })),
      modifier_group_ids: [...p.modifier_group_ids], category_ids: [...p.category_ids], overrides, sales_class: p.sales_class ?? '',
    } : {
      name: '', short_name: '', description: '', sku: '', price: null, tax_category_id: this.ctx.taxCategories().find((c) => c.code === 'food')?.id ?? '',
      color: '#e9ecef', image_url: '', is_active: true, is_quick_access: false, allergens: [], dietary_tags: [], variants: [],
      modifier_group_ids: [], category_ids: [], overrides, sales_class: '',
    };
  }

  addVariant() { this.f?.variants.push({ name: '', price: null, is_default: this.f.variants.length === 0, is_active: true }); }
  setDefault(i: number) { this.f?.variants.forEach((v, idx) => (v.is_default = idx === i)); }

  async save() {
    const f = this.f; if (!f) return;
    const nul = (s: string) => (s.trim() ? s.trim() : null);
    const body = {
      name: f.name, short_name: nul(f.short_name), description: nul(f.description), sku: nul(f.sku), tax_category_id: f.tax_category_id,
      base_price_cents: f.variants.length ? 0 : toCents(f.price), color: f.color === '#e9ecef' ? null : f.color, image_url: nul(f.image_url),
      is_active: f.is_active, is_quick_access: f.is_quick_access, allergens: f.allergens, dietary_tags: f.dietary_tags,
      variants: f.variants.map((v) => ({ ...(v.id ? { id: v.id } : {}), name: v.name, price_cents: toCents(v.price), is_default: v.is_default, is_active: v.is_active })),
      modifier_group_ids: f.modifier_group_ids, category_ids: f.category_ids, sales_class: f.sales_class || null,
      location_overrides: f.overrides.filter((o) => !o.is_available || (o.price !== null && o.price !== undefined && `${o.price}` !== ''))
        .map((o) => ({ location_id: o.location_id, is_available: o.is_available,
          price_cents: o.price !== null && `${o.price}` !== '' && !f.variants.length ? toCents(o.price) : null })),
    };
    this.busy.set(true);
    try {
      if (f.id) await this.api.patch(`/products/${f.id}`, body);
      else await this.api.post('/products', { ...body, restaurant_id: this.ctx.restaurant()?.id });
      this.f = null; this.toasts.success('Product saved'); await this.load();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  async remove() {
    if (!this.f?.id || !confirm('Delete this product? Past orders keep their own copy. Consider marking it inactive instead.')) return;
    try { await this.api.delete(`/products/${this.f.id}`); this.f = null; await this.load(); } catch (e) { this.toasts.error(e); }
  }
}
