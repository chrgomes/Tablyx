import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Api } from '../../core/api';
import { Menu, MenuCategory, Product, SalesClass } from '../../core/models';
import { Modal } from '../../shared/modal';
import { MoneyPipe } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

@Component({
  selector: 'app-menus',
  imports: [FormsModule, Modal, MoneyPipe, RouterLink],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Menus</h1>
      <button class="btn btn-primary" (click)="editMenu()"><i class="bi bi-plus-lg me-1"></i>New menu</button>
    </div>
    <div class="row g-3">
      <div class="col-lg-4">
        <div class="list-group">
          @for (m of menus(); track m.id) {
            <button class="list-group-item list-group-item-action" [class.active]="m.id === selectedId()" (click)="selectedId.set(m.id)">
              <div class="d-flex"><span class="fw-semibold me-auto">{{ m.name }}</span>
                @if (!m.is_active) { <span class="badge text-bg-secondary">Off</span> }</div>
              <div class="small">{{ m.categories.length }} categories · {{ locSummary(m) }}</div>
            </button>
          } @empty { <div class="text-secondary p-3">No menus yet. Create one, then add categories and products.</div> }
        </div>
      </div>
      <div class="col-lg-8">
        @if (selected(); as m) {
          <div class="card mb-3"><div class="card-body d-flex align-items-center">
            <div class="me-auto"><h2 class="h5 mb-0">{{ m.name }}</h2><div class="small text-secondary">{{ m.description }}</div>
              <div class="small">Offered at: {{ locSummary(m) }}</div></div>
            <button class="btn btn-sm btn-outline-secondary me-1" (click)="editMenu(m)">Settings</button>
            <button class="btn btn-sm btn-primary" (click)="editCat()"><i class="bi bi-plus-lg"></i> Category</button>
          </div></div>
          @for (c of m.categories; track c.id; let i = $index) {
            <div class="card mb-2">
              <div class="card-header d-flex align-items-center" [style.border-left]="'6px solid ' + (c.color || '#adb5bd')">
                <span class="fw-semibold me-auto">{{ c.name }} @if (!c.is_active) { <span class="badge text-bg-secondary">Hidden</span> }</span>
                <button class="btn btn-sm btn-link" [disabled]="i === 0" (click)="move(m, i, -1)" aria-label="Move up"><i class="bi bi-arrow-up"></i></button>
                <button class="btn btn-sm btn-link" [disabled]="i === m.categories.length - 1" (click)="move(m, i, 1)" aria-label="Move down"><i class="bi bi-arrow-down"></i></button>
                <button class="btn btn-sm btn-outline-secondary ms-1" (click)="editCat(c)">Edit</button>
                <button class="btn btn-sm btn-outline-primary ms-1" (click)="pick(c)">Products</button>
              </div>
              <ul class="list-group list-group-flush">
                @for (pid of c.product_ids; track pid) {
                  @if (productMap().get(pid); as p) {
                    <li class="list-group-item d-flex small"><span class="me-auto" [class.text-secondary]="!p.is_active">{{ p.name }}</span>
                      <span>{{ p.variants.length ? 'from ' : '' }}{{ priceOf(p) | money }}</span></li>
                  }
                } @empty { <li class="list-group-item small text-secondary">No products — click Products to add.</li> }
              </ul>
            </div>
          }
        }
      </div>
    </div>

    @if (menuForm) {
      <app-modal [title]="menuForm.id ? 'Menu settings' : 'New menu'" (closed)="menuForm = null">
        <form id="mf" class="row g-3" (ngSubmit)="saveMenu()">
          <div class="col-12"><label class="form-label" for="mn">Name</label><input id="mn" class="form-control" name="name" [(ngModel)]="menuForm.name" required placeholder="e.g. All day, Brunch"></div>
          <div class="col-12"><label class="form-label" for="md">Description</label><input id="md" class="form-control" name="desc" [(ngModel)]="menuForm.description"></div>
          <div class="col-12"><span class="form-label d-block">Offered at</span>
            @for (l of ctx.locations(); track l.id) {
              <div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" [id]="'ml' + l.id" [checked]="menuForm.location_ids.includes(l.id)" (change)="toggleIn(menuForm.location_ids, l.id)">
                <label class="form-check-label" [for]="'ml' + l.id">{{ l.name }}</label></div>
            }</div>
          <div class="col-12 form-check ms-2"><input id="ma" class="form-check-input" type="checkbox" name="active" [(ngModel)]="menuForm.is_active">
            <label class="form-check-label" for="ma">Active</label></div>
        </form>
        <div footer>
          @if (menuForm.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteMenu()">Delete</button> }
          <button class="btn btn-secondary" (click)="menuForm = null">Cancel</button><button class="btn btn-primary" form="mf">Save</button></div>
      </app-modal>
    }
    @if (catForm) {
      <app-modal [title]="catForm.id ? 'Edit category' : 'New category'" (closed)="catForm = null">
        <form id="cf" class="row g-3" (ngSubmit)="saveCat()">
          <div class="col-9"><label class="form-label" for="cn">Name</label><input id="cn" class="form-control" name="name" [(ngModel)]="catForm.name" required></div>
          <div class="col-3"><label class="form-label" for="cc">Colour</label><input id="cc" class="form-control form-control-color w-100" type="color" name="color" [(ngModel)]="catForm.color"></div>
          <div class="col-12"><label class="form-label" for="csc">Sales class</label>
            <select id="csc" class="form-select" name="sales_class" [(ngModel)]="catForm.sales_class">
              <option value="food">Food</option><option value="beverage">Beverage (non-alcoholic)</option>
              <option value="alcohol">Alcohol</option><option value="other">Other</option>
            </select>
            <div class="form-text">Reports split sales into food, beverage and alcohol. Products follow their category unless set on the product.</div></div>
          <div class="col-12 form-check ms-2"><input id="ca" class="form-check-input" type="checkbox" name="active" [(ngModel)]="catForm.is_active">
            <label class="form-check-label" for="ca">Visible on POS</label></div>
        </form>
        <div footer>
          @if (catForm.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteCat()">Delete</button> }
          <button class="btn btn-secondary" (click)="catForm = null">Cancel</button><button class="btn btn-primary" form="cf">Save</button></div>
      </app-modal>
    }
    @if (picking) {
      <app-modal [title]="'Products in ' + picking.name" size="lg" (closed)="picking = null">
        <input class="form-control mb-2" placeholder="Filter products" [(ngModel)]="filter" name="filter">
        @if (!products().length) { <p class="text-secondary">No products yet. <a routerLink="/admin/products">Create products</a> first.</p> }
        <div class="list-group">
          @for (p of filtered(); track p.id) {
            <label class="list-group-item d-flex align-items-center gap-2">
              <input class="form-check-input m-0" type="checkbox" [checked]="pickIds.includes(p.id)" (change)="toggleIn(pickIds, p.id)">
              <span class="me-auto">{{ p.name }}</span><span class="small text-secondary">{{ priceOf(p) | money }}</span></label>
          }
        </div>
        <div footer><button class="btn btn-secondary" (click)="picking = null">Cancel</button><button class="btn btn-primary" (click)="savePick()">Save</button></div>
      </app-modal>
    }`,
})
export class MenusPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  menus = signal<Menu[]>([]);
  products = signal<Product[]>([]);
  productMap = computed(() => new Map(this.products().map((p) => [p.id, p])));
  selectedId = signal<string | null>(null);
  selected = computed(() => this.menus().find((m) => m.id === this.selectedId()) ?? this.menus()[0] ?? null);
  menuForm: { id?: string; name: string; description: string; location_ids: string[]; is_active: boolean } | null = null;
  catForm: { id?: string; name: string; color: string; is_active: boolean; sales_class: SalesClass } | null = null;
  picking: MenuCategory | null = null;
  pickIds: string[] = [];
  filter = '';

  ngOnInit() { this.load(); }

  async load() {
    try {
      const rid = this.ctx.restaurant()?.id;
      const [m, p] = await Promise.all([this.api.get<Menu[]>('/menus', { restaurant_id: rid }), this.api.get<Product[]>('/products', { restaurant_id: rid })]);
      this.menus.set(m); this.products.set(p);
    } catch (e) { this.toasts.error(e); }
  }

  filtered() { const f = this.filter.toLowerCase(); return this.products().filter((p) => p.name.toLowerCase().includes(f)); }
  priceOf(p: Product) { return p.variants.length ? Math.min(...p.variants.map((v) => v.price_cents)) : p.base_price_cents; }
  locSummary(m: Menu) { return m.location_ids.map((id) => this.ctx.locationName(id)).join(', ') || 'no locations'; }
  toggleIn(list: string[], id: string) { const i = list.indexOf(id); if (i >= 0) list.splice(i, 1); else list.push(id); }

  editMenu(m?: Menu) {
    this.menuForm = m ? { id: m.id, name: m.name, description: m.description ?? '', location_ids: [...m.location_ids], is_active: m.is_active }
      : { name: '', description: '', location_ids: this.ctx.locations().map((l) => l.id), is_active: true };
  }
  async saveMenu() {
    const f = this.menuForm; if (!f) return;
    const { id, ...body } = f;
    try {
      const saved = id ? await this.api.patch<Menu>(`/menus/${id}`, body)
        : await this.api.post<Menu>('/menus', { ...body, restaurant_id: this.ctx.restaurant()?.id });
      this.menuForm = null; await this.load(); this.selectedId.set(saved.id);
    } catch (e) { this.toasts.error(e); }
  }
  async deleteMenu() {
    if (!this.menuForm?.id || !confirm('Delete this menu and its categories? Products are kept.')) return;
    try { await this.api.delete(`/menus/${this.menuForm.id}`); this.menuForm = null; this.selectedId.set(null); await this.load(); } catch (e) { this.toasts.error(e); }
  }

  editCat(c?: MenuCategory) {
    this.catForm = c ? { id: c.id, name: c.name, color: c.color ?? '#6c757d', is_active: c.is_active, sales_class: c.sales_class ?? 'food' }
      : { name: '', color: '#0d6efd', is_active: true, sales_class: 'food' };
  }
  async saveCat() {
    const f = this.catForm, m = this.selected(); if (!f || !m) return;
    const { id, ...body } = f;
    try {
      if (id) await this.api.patch(`/categories/${id}`, body);
      else await this.api.post(`/menus/${m.id}/categories`, { ...body, sort_order: m.categories.length });
      this.catForm = null; await this.load();
    } catch (e) { this.toasts.error(e); }
  }
  async deleteCat() {
    if (!this.catForm?.id || !confirm('Delete this category? Products are kept.')) return;
    try { await this.api.delete(`/categories/${this.catForm.id}`); this.catForm = null; await this.load(); } catch (e) { this.toasts.error(e); }
  }
  async move(m: Menu, i: number, dir: number) {
    const cats = [...m.categories];
    [cats[i], cats[i + dir]] = [cats[i + dir], cats[i]];
    try { await Promise.all(cats.map((c, idx) => this.api.patch(`/categories/${c.id}`, { sort_order: idx }))); await this.load(); } catch (e) { this.toasts.error(e); }
  }
  pick(c: MenuCategory) { this.picking = c; this.pickIds = [...c.product_ids]; this.filter = ''; }
  async savePick() {
    if (!this.picking) return;
    try { await this.api.patch(`/categories/${this.picking.id}`, { product_ids: this.pickIds }); this.picking = null; await this.load(); } catch (e) { this.toasts.error(e); }
  }
}
