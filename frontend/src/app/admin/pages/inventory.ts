import { CurrencyPipe, DatePipe, DecimalPipe } from '@angular/common';
import { ChangeDetectorRef, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AdminSession } from '../../core/admin-session';
import { ModifierGroup, Product } from '../../core/models';
import {
  FoodCostSummary, InventoryItem, MOVEMENT_LABEL, MovementKind, POLine, ProductCost, PurchaseOrder, Recipe, RecipeLine,
  STOCK_UNITS, StockMovement, StockUnit, SuggestLine, Supplier, UNIT_LABEL, Valuation, compatibleUnits, qty,
} from '../../core/phase6';
import { Modal } from '../../shared/modal';
import { MoneyPipe, toCents } from '../../shared/money';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'stock' | 'movements' | 'purchasing' | 'suppliers' | 'recipes';
type ItemForm = { id?: string; name: string; sku: string; category: string; unit: StockUnit; purchase_unit: string; units_per_purchase: string; cost: string; default_supplier_id: string | null; is_active: boolean };
type StockAction = { kind: 'count' | 'waste' | 'receive' | 'adjust' | 'levels'; item: InventoryItem; quantity: string; unit: StockUnit; cost: string; reason: string; reorder: string; par: string };

@Component({
  selector: 'app-inventory',
  imports: [FormsModule, Modal, MoneyPipe, DatePipe, DecimalPipe, CurrencyPipe],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2 flex-wrap">
      <h1 class="h3 me-auto mb-0">Inventory <small class="text-secondary fs-6">{{ ctx.location()?.name }}</small></h1>
      @if (lowCount()) { <span class="badge text-bg-warning fs-6"><i class="bi bi-exclamation-triangle me-1"></i>{{ lowCount() }} low</span> }
      @if (valuation(); as v) { <span class="text-secondary">Stock value <strong>{{ v.total_cents | money }}</strong></span> }
    </div>
    <ul class="nav nav-tabs mb-3">
      @for (t of tabs; track t.key) {
        <li class="nav-item"><a class="nav-link" role="button" [class.active]="tab() === t.key" (click)="go(t.key)"><i class="bi me-1" [class]="t.icon"></i>{{ t.label }}</a></li>
      }
    </ul>

    @switch (tab()) {
      @case ('stock') {
        <div class="d-flex gap-2 mb-2 flex-wrap">
          <input class="form-control w-auto" placeholder="Search" [(ngModel)]="q" aria-label="Search items">
          <div class="form-check form-switch align-self-center"><input id="lo" class="form-check-input" type="checkbox" [(ngModel)]="lowOnly"><label class="form-check-label" for="lo">Low stock only</label></div>
          <span class="me-auto"></span>
          <button class="btn btn-outline-secondary" (click)="startCount()" [disabled]="!items().length"><i class="bi bi-clipboard-check me-1"></i>Stock count</button>
          @if (canManage) { <button class="btn btn-primary" (click)="editItem()"><i class="bi bi-plus-lg me-1"></i>Item</button> }
        </div>
        <div class="table-responsive"><table class="table table-sm align-middle">
          <thead><tr><th>Item</th><th>Category</th><th class="text-end">On hand</th><th class="text-end">Reorder at</th><th class="text-end">Par</th><th class="text-end">Unit cost</th><th class="text-end">Value</th><th></th></tr></thead>
          <tbody>
            @for (i of shown(); track i.id) {
              <tr [class.table-warning]="i.low">
                <td><a role="button" class="link-body-emphasis fw-semibold" (click)="canManage && editItem(i)">{{ i.name }}</a>
                  @if (i.low) { <span class="badge text-bg-warning ms-1">Low</span> }
                  @if (!i.is_active) { <span class="badge text-bg-secondary ms-1">Inactive</span> }</td>
                <td class="text-secondary">{{ i.category }}</td>
                <td class="text-end" [class.text-danger]="+i.on_hand < 0">{{ q4(i.on_hand) }} {{ unit(i.unit) }}</td>
                <td class="text-end">{{ q4(i.reorder_point) }}</td><td class="text-end">{{ q4(i.par_level) }}</td>
                <td class="text-end">{{ +i.cost_cents / 100 | number: '1.2-4' }}</td>
                <td class="text-end">{{ i.value_cents | money }}</td>
                <td class="text-end text-nowrap">
                  <div class="btn-group btn-group-sm">
                    <button class="btn btn-outline-secondary" (click)="act('receive', i)" title="Receive"><i class="bi bi-box-arrow-in-down"></i></button>
                    <button class="btn btn-outline-secondary" (click)="act('waste', i)" title="Waste"><i class="bi bi-trash3"></i></button>
                    @if (canManage) {
                      <button class="btn btn-outline-secondary" (click)="act('adjust', i)" title="Adjust"><i class="bi bi-plus-slash-minus"></i></button>
                      <button class="btn btn-outline-secondary" (click)="act('levels', i)" title="Reorder levels"><i class="bi bi-bell"></i></button>
                    }
                    <button class="btn btn-outline-secondary" (click)="history(i)" title="History"><i class="bi bi-clock-history"></i></button>
                  </div></td>
              </tr>
            } @empty { <tr><td colspan="8" class="text-center text-secondary py-4">No inventory items yet. Add ingredients, then link them to products under Recipes.</td></tr> }
          </tbody>
        </table></div>
        @if (valuation(); as v) {
          <div class="small text-secondary">By category: @for (c of v.by_category; track c.category) { <span class="me-3">{{ c.category || 'Other' }} {{ c.value_cents | money }}</span> }</div>
        }
      }
      @case ('movements') {
        <div class="d-flex gap-2 mb-2 flex-wrap">
          <select class="form-select w-auto" [(ngModel)]="mvKind" (ngModelChange)="loadMovements()" aria-label="Kind">
            <option value="">All movements</option>@for (k of kinds; track k) { <option [value]="k">{{ mlabel[k] }}</option> }</select>
          <select class="form-select w-auto" [(ngModel)]="mvItem" (ngModelChange)="loadMovements()" aria-label="Item">
            <option value="">All items</option>@for (i of items(); track i.id) { <option [value]="i.id">{{ i.name }}</option> }</select>
          <span class="align-self-center text-secondary small">{{ mvTotal() }} movements</span>
        </div>
        <div class="table-responsive"><table class="table table-sm align-middle">
          <thead><tr><th>When</th><th>Item</th><th>Movement</th><th class="text-end">Qty</th><th class="text-end">Value</th><th class="text-end">On hand after</th><th>Reason</th><th>By</th></tr></thead>
          <tbody>@for (m of movements(); track m.id) {
            <tr><td class="text-nowrap small">{{ m.created_at | date: 'MMM d, h:mm a' }}</td><td>{{ m.item_name }}</td>
              <td><span class="badge" [class]="badge(m.kind)">{{ mlabel[m.kind] }}</span></td>
              <td class="text-end" [class.text-danger]="+m.quantity < 0">{{ q4(m.quantity) }} {{ unit(m.unit) }}</td>
              <td class="text-end">{{ m.value_cents | money }}</td><td class="text-end">{{ q4(m.on_hand_after) }}</td>
              <td class="small">{{ m.reason }}@if (m.order_number) { <span class="text-secondary"> · order #{{ m.order_number }}</span> }</td>
              <td class="small">{{ m.employee_name }}</td></tr>
          } @empty { <tr><td colspan="8" class="text-center text-secondary py-4">No stock movements</td></tr> }</tbody>
        </table></div>
      }
      @case ('purchasing') {
        <div class="d-flex gap-2 mb-2">
          <span class="me-auto"></span>
          @if (canManage) {
            <button class="btn btn-outline-primary" (click)="newPo(true)"><i class="bi bi-magic me-1"></i>Order low stock</button>
            <button class="btn btn-primary" (click)="newPo(false)"><i class="bi bi-plus-lg me-1"></i>Purchase order</button>
          }
        </div>
        <table class="table table-sm align-middle">
          <thead><tr><th>PO</th><th>Supplier</th><th>Status</th><th>Created</th><th>Expected</th><th class="text-end">Total</th><th></th></tr></thead>
          <tbody>@for (p of pos(); track p.id) {
            <tr><td class="fw-semibold">#{{ p.number }}</td><td>{{ p.supplier_name }}</td><td><span class="badge" [class]="poBadge(p.status)">{{ p.status }}</span></td>
              <td class="small">{{ p.created_at | date: 'MMM d' }}</td><td class="small">{{ p.expected_on | date: 'MMM d' }}</td>
              <td class="text-end">{{ p.total_cents | money }}</td>
              <td class="text-end"><button class="btn btn-sm btn-outline-secondary" (click)="openPo(p)">Open</button></td></tr>
          } @empty { <tr><td colspan="7" class="text-center text-secondary py-4">No purchase orders</td></tr> }</tbody>
        </table>
      }
      @case ('suppliers') {
        <div class="d-flex mb-2"><span class="me-auto"></span>@if (canManage) { <button class="btn btn-primary" (click)="editSupplier()"><i class="bi bi-plus-lg me-1"></i>Supplier</button> }</div>
        <table class="table table-sm align-middle">
          <thead><tr><th>Supplier</th><th>Contact</th><th>Email</th><th>Phone</th><th>Lead time</th><th></th></tr></thead>
          <tbody>@for (s of suppliers(); track s.id) {
            <tr [class.text-secondary]="!s.is_active"><td class="fw-semibold">{{ s.name }}</td><td>{{ s.contact_name }}</td><td>{{ s.email }}</td><td>{{ s.phone }}</td>
              <td>@if (s.lead_days !== null) { {{ s.lead_days }} days }</td>
              <td class="text-end">@if (canManage) { <button class="btn btn-sm btn-outline-secondary" (click)="editSupplier(s)">Edit</button> }</td></tr>
          } @empty { <tr><td colspan="6" class="text-center text-secondary py-4">No suppliers</td></tr> }</tbody>
        </table>
      }
      @case ('recipes') {
        @if (summary(); as s) {
          <div class="row g-3 mb-3">
            <div class="col-6 col-md-3"><div class="card"><div class="card-body py-2"><div class="small text-secondary">Net sales (30 days)</div><div class="fs-5">{{ s.net_sales_cents | money }}</div></div></div></div>
            <div class="col-6 col-md-3"><div class="card"><div class="card-body py-2"><div class="small text-secondary">Food cost (recipes)</div><div class="fs-5">{{ s.usage_cents | money }} @if (s.food_cost_percent !== null) { <small class="text-secondary">{{ s.food_cost_percent }}%</small> }</div></div></div></div>
            <div class="col-6 col-md-3"><div class="card"><div class="card-body py-2"><div class="small text-secondary">Waste</div><div class="fs-5">{{ s.waste_cents | money }}</div></div></div></div>
            <div class="col-6 col-md-3"><div class="card"><div class="card-body py-2"><div class="small text-secondary">Actual food cost</div><div class="fs-5">@if (s.actual_food_cost_percent !== null) { {{ s.actual_food_cost_percent }}% } @else { — }</div></div></div></div>
          </div>
        }
        <div class="d-flex gap-2 mb-2"><input class="form-control w-auto" placeholder="Search products" [(ngModel)]="rq" aria-label="Search products">
          <div class="form-check form-switch align-self-center"><input id="nr" class="form-check-input" type="checkbox" [(ngModel)]="noRecipe"><label class="form-check-label" for="nr">Without a recipe</label></div>
          <span class="me-auto"></span><button class="btn btn-outline-secondary" (click)="pickModifier = true">Modifier recipes</button></div>
        <table class="table table-sm align-middle">
          <thead><tr><th>Product</th><th class="text-end">Price</th><th class="text-end">Recipe cost</th><th class="text-end">Food cost %</th><th></th></tr></thead>
          <tbody>@for (c of costsShown(); track c.product_id + (c.variant_id ?? '')) {
            <tr><td>{{ c.name }} @if (c.variant_name) { <span class="text-secondary">· {{ c.variant_name }}</span> }</td>
              <td class="text-end">{{ c.price_cents | money }}</td><td class="text-end">{{ c.has_recipe ? (c.cost_cents | money) : '—' }}</td>
              <td class="text-end">@if (c.has_recipe && c.food_cost_percent !== null) { <span [class.text-danger]="c.food_cost_percent > 35" [class.text-success]="c.food_cost_percent <= 30">{{ c.food_cost_percent }}%</span> }</td>
              <td class="text-end"><button class="btn btn-sm btn-outline-secondary" (click)="openRecipe(c.product_id)">{{ c.has_recipe ? 'Edit recipe' : 'Add recipe' }}</button></td></tr>
          } @empty { <tr><td colspan="5" class="text-center text-secondary py-4">No products</td></tr> }</tbody>
        </table>
      }
    }

    @if (itemForm; as f) {
      <app-modal [title]="f.id ? 'Edit ' + f.name : 'New inventory item'" (closed)="itemForm = null">
        <form id="if" class="row g-3" (ngSubmit)="saveItem()">
          <div class="col-8"><label class="form-label" for="i1">Name</label><input id="i1" class="form-control" name="n" [(ngModel)]="f.name" required></div>
          <div class="col-4"><label class="form-label" for="i2">SKU</label><input id="i2" class="form-control" name="s" [(ngModel)]="f.sku"></div>
          <div class="col-6"><label class="form-label" for="i3">Category</label><input id="i3" class="form-control" name="c" [(ngModel)]="f.category" list="cats" placeholder="Produce, Dairy…">
            <datalist id="cats">@for (c of categories(); track c) { <option [value]="c"></option> }</datalist></div>
          <div class="col-6"><label class="form-label" for="i4">Counted in</label><select id="i4" class="form-select" name="u" [(ngModel)]="f.unit">@for (u of units; track u) { <option [value]="u">{{ unit(u) }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="i5">Bought as</label><input id="i5" class="form-control" name="pu" [(ngModel)]="f.purchase_unit" placeholder="case, 10 kg bag"></div>
          <div class="col-6"><label class="form-label" for="i6">{{ unit(f.unit) }} per purchase unit</label><input id="i6" class="form-control" type="number" min="0.0001" step="any" name="upp" [(ngModel)]="f.units_per_purchase" required></div>
          <div class="col-6"><label class="form-label" for="i7">Cost per {{ unit(f.unit) }} ($)</label><input id="i7" class="form-control" type="number" min="0" step="any" name="cost" [(ngModel)]="f.cost">
            <div class="form-text">Updated automatically (weighted average) when stock is received.</div></div>
          <div class="col-6"><label class="form-label" for="i8">Supplier</label><select id="i8" class="form-select" name="sup" [(ngModel)]="f.default_supplier_id"><option [ngValue]="null">—</option>@for (s of suppliers(); track s.id) { <option [ngValue]="s.id">{{ s.name }}</option> }</select></div>
          <div class="col-12 form-check ms-2"><input id="i9" class="form-check-input" type="checkbox" name="a" [(ngModel)]="f.is_active"><label class="form-check-label" for="i9">Active</label></div>
        </form>
        <div footer>@if (f.id) { <button class="btn btn-outline-danger me-auto" (click)="deleteItem(f.id)">Remove</button> }
          <button class="btn btn-secondary" (click)="itemForm = null">Cancel</button><button class="btn btn-primary" form="if">Save</button></div>
      </app-modal>
    }

    @if (action; as a) {
      <app-modal [title]="actionTitle(a)" (closed)="action = null">
        <form id="af" class="row g-3" (ngSubmit)="saveAction()">
          <p class="col-12 mb-0 text-secondary">On hand: {{ q4(a.item.on_hand) }} {{ unit(a.item.unit) }}</p>
          @if (a.kind === 'levels') {
            <div class="col-6"><label class="form-label" for="a1">Low-stock alert at</label><input id="a1" class="form-control" type="number" min="0" step="any" name="r" [(ngModel)]="a.reorder"></div>
            <div class="col-6"><label class="form-label" for="a2">Par level (order up to)</label><input id="a2" class="form-control" type="number" min="0" step="any" name="p" [(ngModel)]="a.par"></div>
          } @else {
            <div class="col-7"><label class="form-label" for="a3">{{ a.kind === 'count' ? 'Counted' : a.kind === 'adjust' ? 'Add (negative to remove)' : 'Quantity' }}</label>
              <input id="a3" class="form-control" type="number" step="any" name="q" [(ngModel)]="a.quantity" required></div>
            <div class="col-5"><label class="form-label" for="a4">Unit</label>
              <select id="a4" class="form-select" name="u" [(ngModel)]="a.unit" [disabled]="a.kind !== 'waste'">@for (u of compat(a.item.unit); track u) { <option [value]="u">{{ unit(u) }}</option> }</select></div>
            @if (a.kind === 'receive') { <div class="col-12"><label class="form-label" for="a5">Cost per {{ unit(a.item.unit) }} ($)</label><input id="a5" class="form-control" type="number" min="0" step="any" name="c" [(ngModel)]="a.cost" required></div> }
            @if (a.kind !== 'count') { <div class="col-12"><label class="form-label" for="a6">Reason</label><input id="a6" class="form-control" name="re" [(ngModel)]="a.reason" [required]="a.kind !== 'receive'" maxlength="200" [placeholder]="a.kind === 'waste' ? 'Spoiled, dropped, expired…' : ''"></div> }
          }
        </form>
        <div footer><button class="btn btn-secondary" (click)="action = null">Cancel</button><button class="btn btn-primary" form="af">Save</button></div>
      </app-modal>
    }

    @if (counting) {
      <app-modal title="Stock count" size="lg" (closed)="counting = null">
        <p class="small text-secondary">Enter what is on the shelf. Leave blank to skip an item. Differences are recorded as count variances.</p>
        <table class="table table-sm align-middle"><thead><tr><th>Item</th><th class="text-end">Expected</th><th style="width: 9rem">Counted</th></tr></thead>
          <tbody>@for (i of items(); track i.id) {
            <tr><td>{{ i.name }}</td><td class="text-end text-secondary">{{ q4(i.on_hand) }} {{ unit(i.unit) }}</td>
              <td><input class="form-control form-control-sm" type="number" min="0" step="any" [attr.aria-label]="'Counted ' + i.name" [(ngModel)]="counting[i.id]"></td></tr>
          }</tbody></table>
        <div footer><button class="btn btn-secondary" (click)="counting = null">Cancel</button><button class="btn btn-primary" (click)="saveCount()">Save count</button></div>
      </app-modal>
    }

    @if (supplierForm; as s) {
      <app-modal [title]="s.id ? 'Edit supplier' : 'New supplier'" (closed)="supplierForm = null">
        <form id="sf" class="row g-3" (ngSubmit)="saveSupplier()">
          <div class="col-12"><label class="form-label" for="s1">Name</label><input id="s1" class="form-control" name="n" [(ngModel)]="s.name" required></div>
          <div class="col-6"><label class="form-label" for="s2">Contact</label><input id="s2" class="form-control" name="c" [(ngModel)]="s.contact_name"></div>
          <div class="col-6"><label class="form-label" for="s3">Phone</label><input id="s3" class="form-control" name="p" [(ngModel)]="s.phone"></div>
          <div class="col-6"><label class="form-label" for="s4">Email</label><input id="s4" class="form-control" type="email" name="e" [(ngModel)]="s.email"></div>
          <div class="col-3"><label class="form-label" for="s5">Lead days</label><input id="s5" class="form-control" type="number" min="0" name="l" [(ngModel)]="s.lead_days"></div>
          <div class="col-3"><label class="form-label" for="s6">Account #</label><input id="s6" class="form-control" name="a" [(ngModel)]="s.account_number"></div>
          <div class="col-12"><label class="form-label" for="s7">Notes</label><textarea id="s7" class="form-control" rows="2" name="no" [(ngModel)]="s.notes"></textarea></div>
          <div class="col-12 form-check ms-2"><input id="s8" class="form-check-input" type="checkbox" name="ac" [(ngModel)]="s.is_active"><label class="form-check-label" for="s8">Active</label></div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="supplierForm = null">Cancel</button><button class="btn btn-primary" form="sf">Save</button></div>
      </app-modal>
    }

    @if (po; as p) {
      <app-modal [title]="p.id ? 'Purchase order #' + p.number : 'New purchase order'" size="xl" (closed)="po = null">
        <div class="row g-3 mb-3">
          <div class="col-md-4"><label class="form-label" for="p1">Supplier</label>
            <select id="p1" class="form-select" [(ngModel)]="p.supplier_id" [disabled]="p.status !== 'draft'">@for (s of activeSuppliers(); track s.id) { <option [value]="s.id">{{ s.name }}</option> }</select></div>
          <div class="col-md-3"><label class="form-label" for="p2">Expected</label><input id="p2" class="form-control" type="date" [(ngModel)]="p.expected" [disabled]="!['draft','sent'].includes(p.status)"></div>
          <div class="col-md-5"><label class="form-label" for="p3">Notes</label><input id="p3" class="form-control" [(ngModel)]="p.notes" [disabled]="!['draft','sent'].includes(p.status)"></div>
        </div>
        <table class="table table-sm align-middle">
          <thead><tr><th>Item</th><th style="width: 8rem">Qty</th><th>Unit</th><th style="width: 9rem">Cost / unit ($)</th><th class="text-end">Line</th>
            @if (receiving(p)) { <th class="text-end">Received</th><th style="width: 8rem">Receive now</th> }<th></th></tr></thead>
          <tbody>@for (l of p.lines; track $index) {
            <tr><td>@if (p.status === 'draft') {
                  <select class="form-select form-select-sm" [(ngModel)]="l.item_id" aria-label="Item">@for (i of items(); track i.id) { <option [value]="i.id">{{ i.name }}</option> }</select>
                } @else { {{ l.item_name }} }</td>
              <td><input class="form-control form-control-sm" type="number" min="0.0001" step="any" [(ngModel)]="l.quantity" [disabled]="p.status !== 'draft'" aria-label="Quantity"></td>
              <td class="small text-secondary">{{ purchaseUnit(l.item_id) }}</td>
              <td><input class="form-control form-control-sm" type="number" min="0" step="0.01" [(ngModel)]="l.cost" [disabled]="!['draft','sent','partial'].includes(p.status)" aria-label="Unit cost"></td>
              <td class="text-end">{{ toCents(+l.cost * +l.quantity) | money }}</td>
              @if (receiving(p)) { <td class="text-end">{{ q4(l.received_quantity) }}</td>
                <td><input class="form-control form-control-sm" type="number" min="0" step="any" [(ngModel)]="l.receive" aria-label="Receive now"></td> }
              <td>@if (p.status === 'draft') { <button class="btn btn-sm btn-link text-danger" (click)="p.lines.splice($index, 1)" aria-label="Remove line"><i class="bi bi-x-lg"></i></button> }</td></tr>
          }</tbody>
        </table>
        @if (p.status === 'draft') { <button class="btn btn-sm btn-outline-secondary" (click)="addPoLine()"><i class="bi bi-plus-lg"></i> Line</button> }
        <div class="text-end fs-5">Total {{ poTotal() | money }}</div>
        <div footer>
          @if (p.id && ['draft','sent'].includes(p.status)) { <button class="btn btn-outline-danger me-auto" (click)="poAction('cancel')">Cancel order</button> }
          <button class="btn btn-secondary" (click)="po = null">Close</button>
          @if (p.status === 'draft' || p.status === 'sent') { <button class="btn btn-outline-primary" (click)="savePo()">Save</button> }
          @if (p.id && p.status === 'draft') { <button class="btn btn-primary" (click)="poAction('send')">Mark as ordered</button> }
          @if (receiving(p)) {
            <button class="btn btn-outline-success" (click)="receivePo(true)">Receive & close</button>
            <button class="btn btn-success" (click)="receivePo(false)">Receive</button>
          }
        </div>
      </app-modal>
    }

    @if (recipe; as r) {
      <app-modal [title]="'Recipe — ' + r.title" size="lg" (closed)="recipe = null">
        <p class="small text-secondary">Quantities for one item as sold. These are deducted from stock when the item is sent to the kitchen.
          @if (r.variants.length) { Lines for a size replace the general line for the same ingredient. }</p>
        <table class="table table-sm align-middle">
          <thead><tr><th>Ingredient</th>@if (r.variants.length) { <th>Size</th> }<th style="width: 8rem">Qty</th><th style="width: 7rem">Unit</th><th class="text-end">Cost</th><th></th></tr></thead>
          <tbody>@for (l of r.lines; track $index) {
            <tr><td><select class="form-select form-select-sm" [(ngModel)]="l.item_id" (ngModelChange)="l.unit = itemUnit(l.item_id)" aria-label="Ingredient">@for (i of items(); track i.id) { <option [value]="i.id">{{ i.name }}</option> }</select></td>
              @if (r.variants.length) { <td><select class="form-select form-select-sm" [(ngModel)]="l.variant_id" aria-label="Size"><option [ngValue]="null">All sizes</option>@for (v of r.variants; track v.id) { <option [ngValue]="v.id">{{ v.name }}</option> }</select></td> }
              <td><input class="form-control form-control-sm" type="number" min="0.0001" step="any" [(ngModel)]="l.quantity" aria-label="Quantity"></td>
              <td><select class="form-select form-select-sm" [(ngModel)]="l.unit" aria-label="Unit">@for (u of compat(itemUnit(l.item_id)); track u) { <option [value]="u">{{ unit(u) }}</option> }</select></td>
              <td class="text-end small">@if (l.cost_cents) { {{ +l.cost_cents / 100 | currency: 'CAD' : 'symbol-narrow' : '1.2-4' }} }</td>
              <td><button class="btn btn-sm btn-link text-danger" (click)="r.lines.splice($index, 1)" aria-label="Remove"><i class="bi bi-x-lg"></i></button></td></tr>
          }</tbody>
        </table>
        <button class="btn btn-sm btn-outline-secondary" (click)="r.lines.push({ item_id: items()[0]?.id ?? '', variant_id: null, quantity: '1', unit: items()[0]?.unit ?? 'each' })" [disabled]="!items().length"><i class="bi bi-plus-lg"></i> Ingredient</button>
        @if (r.cost !== null) { <div class="text-end">Recipe cost <strong>{{ r.cost | money }}</strong></div> }
        <div footer><button class="btn btn-secondary" (click)="recipe = null">Cancel</button><button class="btn btn-primary" (click)="saveRecipe()">Save recipe</button></div>
      </app-modal>
    }

    @if (pickModifier) {
      <app-modal title="Modifier recipes" (closed)="pickModifier = false">
        <p class="small text-secondary">Add-ons that use stock (extra cheese, bacon) can deduct their own ingredients.</p>
        @for (g of groups(); track g.id) {
          <div class="fw-semibold mt-2">{{ g.name }}</div>
          @for (mo of g.modifiers; track mo.id) { <button class="btn btn-sm btn-outline-secondary me-1 mb-1" (click)="openModifierRecipe(g, mo.id!, mo.name)">{{ mo.name }}</button> }
        }
        <div footer><button class="btn btn-secondary" (click)="pickModifier = false">Close</button></div>
      </app-modal>
    }

    @if (hist(); as h) {
      <app-modal [title]="'History — ' + h.item.name" size="lg" (closed)="hist.set(null)">
        <table class="table table-sm"><thead><tr><th>When</th><th>Movement</th><th class="text-end">Qty</th><th class="text-end">After</th><th>Reason</th></tr></thead>
          <tbody>@for (m of h.rows; track m.id) {
            <tr><td class="small text-nowrap">{{ m.created_at | date: 'MMM d, h:mm a' }}</td><td>{{ mlabel[m.kind] }}</td><td class="text-end">{{ q4(m.quantity) }}</td><td class="text-end">{{ q4(m.on_hand_after) }}</td><td class="small">{{ m.reason }}</td></tr>
          } @empty { <tr><td colspan="5" class="text-secondary text-center">No history</td></tr> }</tbody></table>
        <div footer><button class="btn btn-secondary" (click)="hist.set(null)">Close</button></div>
      </app-modal>
    }`,
})
export class InventoryPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  private cdr = inject(ChangeDetectorRef);
  private session = inject(AdminSession);
  ctx = inject(AdminContext);
  canManage = this.session.has('inventory.manage');
  tabs: { key: Tab; label: string; icon: string }[] = [
    { key: 'stock', label: 'Stock', icon: 'bi-box-seam' }, { key: 'movements', label: 'Stock history', icon: 'bi-arrow-left-right' },
    { key: 'purchasing', label: 'Purchase orders', icon: 'bi-truck' }, { key: 'suppliers', label: 'Suppliers', icon: 'bi-shop' },
    ...(this.canManage ? [{ key: 'recipes' as Tab, label: 'Recipes & food cost', icon: 'bi-calculator' }] : []),
  ];
  tab = signal<Tab>('stock');
  units = STOCK_UNITS;
  kinds = Object.keys(MOVEMENT_LABEL) as MovementKind[];
  mlabel = MOVEMENT_LABEL;
  toCents = toCents;
  q = ''; lowOnly = false; rq = ''; noRecipe = false; mvKind = ''; mvItem = '';
  items = signal<InventoryItem[]>([]);
  suppliers = signal<Supplier[]>([]);
  activeSuppliers = computed(() => this.suppliers().filter((s) => s.is_active));
  movements = signal<StockMovement[]>([]);
  mvTotal = signal(0);
  pos = signal<PurchaseOrder[]>([]);
  costs = signal<ProductCost[]>([]);
  products = signal<Product[]>([]);
  groups = signal<ModifierGroup[]>([]);
  summary = signal<FoodCostSummary | null>(null);
  valuation = signal<Valuation | null>(null);
  hist = signal<{ item: InventoryItem; rows: StockMovement[] } | null>(null);
  lowCount = computed(() => this.items().filter((i) => i.low).length);
  categories = computed(() => [...new Set(this.items().map((i) => i.category).filter((c): c is string => !!c))].sort());
  itemForm: ItemForm | null = null;
  action: StockAction | null = null;
  counting: Record<string, string> | null = null;
  supplierForm: Partial<Supplier> | null = null;
  po: { id?: string; number?: number; status: string; supplier_id: string; expected: string; notes: string; lines: (Partial<POLine> & { item_id: string; quantity: string; cost: string; receive?: string })[] } | null = null;
  recipe: { kind: 'product' | 'modifier'; id: string; title: string; variants: { id: string; name: string }[]; lines: RecipeLine[]; cost: number | null } | null = null;
  pickModifier = false;

  constructor() { effect(() => { const id = this.ctx.location()?.id; if (id) untracked(() => this.loadAll(id)); }); }

  shown() {
    const q = this.q.trim().toLowerCase();
    return this.items().filter((i) => (!this.lowOnly || i.low) && (!q || i.name.toLowerCase().includes(q) || (i.sku ?? '').toLowerCase().includes(q)));
  }
  costsShown() {
    const q = this.rq.trim().toLowerCase();
    return this.costs().filter((c) => (!this.noRecipe || !c.has_recipe) && (!q || c.name.toLowerCase().includes(q)));
  }
  q4 = qty;
  unit = (u: StockUnit | null | undefined) => (u ? UNIT_LABEL[u] : '');
  compat = compatibleUnits;
  itemUnit = (id: string): StockUnit => this.items().find((i) => i.id === id)?.unit ?? 'each';
  purchaseUnit(id: string) { const i = this.items().find((x) => x.id === id); return i ? (i.purchase_unit || UNIT_LABEL[i.unit]) : ''; }
  badge(k: MovementKind) { return { sale: 'text-bg-secondary', sale_return: 'text-bg-info', waste: 'text-bg-danger', adjustment: 'text-bg-warning', receive: 'text-bg-success', count: 'text-bg-primary' }[k]; }
  poBadge(s: string) { return { draft: 'text-bg-secondary', sent: 'text-bg-primary', partial: 'text-bg-warning', received: 'text-bg-success', cancelled: 'text-bg-light' }[s] ?? ''; }
  receiving = (p: { id?: string; status: string }) => !!p.id && (p.status === 'sent' || p.status === 'partial');
  actionTitle(a: StockAction) { return { count: 'Count', waste: 'Record waste', receive: 'Receive stock', adjust: 'Adjust stock', levels: 'Reorder levels' }[a.kind] + ' — ' + a.item.name; }
  poTotal() { return (this.po?.lines ?? []).reduce((s, l) => s + toCents(+l.cost * +l.quantity), 0); }

  go(t: Tab) {
    this.tab.set(t);
    const loc = this.ctx.location()?.id; if (!loc) return;
    if (t === 'movements') this.loadMovements();
    if (t === 'purchasing') this.loadPos();
    if (t === 'recipes') this.loadCosts();
  }

  async loadAll(loc: string) {
    try {
      const [items, sup] = await Promise.all([
        this.api.get<InventoryItem[]>('/inventory/items', { location_id: loc, include_inactive: this.canManage }),
        this.api.get<Supplier[]>('/inventory/suppliers')]);
      this.items.set(items); this.suppliers.set(sup);
      if (this.canManage) this.valuation.set(await this.api.get<Valuation>('/inventory/valuation', { location_id: loc }));
      this.go(this.tab());
    } catch (e) { this.toasts.error(e); }
  }
  private reload() { const id = this.ctx.location()?.id; if (id) this.loadAll(id); }

  async loadMovements() {
    const loc = this.ctx.location()?.id; if (!loc) return;
    try {
      const r = await this.api.get<{ items: StockMovement[]; total: number }>('/inventory/movements', { location_id: loc, kind: this.mvKind || null, item_id: this.mvItem || null, limit: 200 });
      this.movements.set(r.items); this.mvTotal.set(r.total);
    } catch (e) { this.toasts.error(e); }
  }
  async loadPos() {
    const loc = this.ctx.location()?.id; if (!loc) return;
    try { this.pos.set(await this.api.get<PurchaseOrder[]>('/inventory/purchase-orders', { location_id: loc })); } catch (e) { this.toasts.error(e); }
  }
  async loadCosts() {
    const loc = this.ctx.location()?.id; const rid = this.ctx.restaurant()?.id; if (!loc || !rid) return;
    // the last 30 business days (7b: sales count on the business day they closed in, as in Reports)
    const day = (d: Date) => d.toLocaleDateString('en-CA');
    const end = new Date(); const start = new Date(end.getTime() - 29 * 86400000);
    try {
      const [c, s, p, g] = await Promise.all([
        this.api.get<ProductCost[]>('/inventory/food-cost/products', { restaurant_id: rid }),
        this.api.get<FoodCostSummary>('/inventory/food-cost/summary', { location_id: loc, start_day: day(start), end_day: day(end) }),
        this.api.get<Product[]>('/products', { restaurant_id: rid }), this.api.get<ModifierGroup[]>('/modifier-groups', { restaurant_id: rid })]);
      this.costs.set(c); this.summary.set(s); this.products.set(p); this.groups.set(g);
    } catch (e) { this.toasts.error(e); }
  }

  // ----- items -----
  editItem(i?: InventoryItem) {
    this.itemForm = i ? { id: i.id, name: i.name, sku: i.sku ?? '', category: i.category ?? '', unit: i.unit, purchase_unit: i.purchase_unit ?? '', units_per_purchase: qty(i.units_per_purchase), cost: String(+i.cost_cents / 100), default_supplier_id: i.default_supplier_id, is_active: i.is_active }
      : { name: '', sku: '', category: '', unit: 'each', purchase_unit: '', units_per_purchase: '1', cost: '0', default_supplier_id: null, is_active: true };
  }
  async saveItem() {
    const f = this.itemForm!;
    const body = { name: f.name, sku: f.sku || null, category: f.category || null, unit: f.unit, purchase_unit: f.purchase_unit || null, units_per_purchase: String(f.units_per_purchase), cost_cents: (Number(f.cost || 0) * 100).toFixed(4), default_supplier_id: f.default_supplier_id, is_active: f.is_active };
    try {
      if (f.id) await this.api.patch(`/inventory/items/${f.id}`, body); else await this.api.post('/inventory/items', body);
      this.itemForm = null; this.toasts.success('Item saved'); this.reload();
    } catch (e) { this.toasts.error(e); }
  }
  async deleteItem(id: string) {
    if (!confirm('Remove this item? Items with stock history are deactivated instead.')) return;
    try { await this.api.delete(`/inventory/items/${id}`); this.itemForm = null; this.reload(); } catch (e) { this.toasts.error(e); }
  }

  // ----- stock actions -----
  act(kind: StockAction['kind'], item: InventoryItem) {
    this.action = { kind, item, quantity: '', unit: item.unit, cost: String(+item.cost_cents / 100), reason: '', reorder: qty(item.reorder_point), par: qty(item.par_level) };
  }
  async saveAction() {
    const a = this.action!; const loc = this.ctx.location()!.id;
    try {
      if (a.kind === 'levels') {
        await this.api.put(`/inventory/items/${a.item.id}/levels/${loc}`, { reorder_point: a.reorder === '' ? null : String(a.reorder), par_level: a.par === '' ? null : String(a.par) });
      } else if (a.kind === 'waste') {
        await this.api.post('/inventory/waste', { location_id: loc, reason: a.reason, lines: [{ item_id: a.item.id, quantity: String(a.quantity), unit: a.unit }] });
      } else if (a.kind === 'receive') {
        await this.api.post('/inventory/receive', { location_id: loc, item_id: a.item.id, quantity: String(a.quantity), unit_cost_cents: (Number(a.cost) * 100).toFixed(4), reason: a.reason || null });
      } else if (a.kind === 'adjust') {
        await this.api.post('/inventory/adjustments', { location_id: loc, item_id: a.item.id, quantity: String(a.quantity), reason: a.reason });
      } else {
        await this.api.post('/inventory/counts', { location_id: loc, lines: [{ item_id: a.item.id, counted: String(a.quantity) }] });
      }
      this.action = null; this.toasts.success('Saved'); this.reload();
    } catch (e) { this.toasts.error(e); }
  }
  startCount() { this.counting = {}; }
  async saveCount() {
    const lines = Object.entries(this.counting ?? {}).filter(([, v]) => v !== '' && v !== null && v !== undefined).map(([item_id, v]) => ({ item_id, counted: String(v) }));
    if (!lines.length) { this.counting = null; return; }
    try {
      const r = await this.api.post<StockMovement[]>('/inventory/counts', { location_id: this.ctx.location()!.id, lines });
      this.counting = null; this.toasts.success(`Count saved (${r.length} changed)`); this.reload();
    } catch (e) { this.toasts.error(e); }
  }
  async history(i: InventoryItem) {
    try {
      const r = await this.api.get<{ items: StockMovement[] }>('/inventory/movements', { location_id: this.ctx.location()!.id, item_id: i.id, limit: 100 });
      this.hist.set({ item: i, rows: r.items });
    } catch (e) { this.toasts.error(e); }
  }

  // ----- suppliers -----
  editSupplier(s?: Supplier) { this.supplierForm = s ? { ...s } : { name: '', is_active: true }; }
  async saveSupplier() {
    const s = this.supplierForm!;
    const body = { name: s.name, contact_name: s.contact_name || null, email: s.email || null, phone: s.phone || null, address: s.address || null, account_number: s.account_number || null, lead_days: s.lead_days ?? null, notes: s.notes || null, is_active: s.is_active ?? true };
    try {
      if (s.id) await this.api.patch(`/inventory/suppliers/${s.id}`, body); else await this.api.post('/inventory/suppliers', body);
      this.supplierForm = null; this.suppliers.set(await this.api.get<Supplier[]>('/inventory/suppliers'));
    } catch (e) { this.toasts.error(e); }
  }

  // ----- purchase orders -----
  async newPo(fromLow: boolean) {
    if (!this.activeSuppliers().length) { this.toasts.show('Add a supplier first', 'warning'); return; }
    const supplier = this.activeSuppliers()[0].id;
    let lines: NonNullable<InventoryPage['po']>['lines'] = [];
    if (fromLow) {
      try {
        const sug = await this.api.get<SuggestLine[]>('/inventory/purchase-orders/suggest', { location_id: this.ctx.location()!.id });
        if (!sug.length) { this.toasts.show('Nothing is below its reorder point', 'info'); return; }
        lines = sug.map((s) => ({ item_id: s.item_id, quantity: qty(s.quantity), cost: String(s.unit_cost_cents / 100) }));
      } catch (e) { this.toasts.error(e); return; }
    }
    this.po = { status: 'draft', supplier_id: supplier, expected: '', notes: '', lines };
    this.cdr.markForCheck();
  }
  openPo(p: PurchaseOrder) {
    this.po = { id: p.id, number: p.number, status: p.status, supplier_id: p.supplier_id, expected: p.expected_on?.slice(0, 10) ?? '', notes: p.notes ?? '',
      lines: p.lines.map((l) => ({ ...l, quantity: qty(l.quantity), cost: String(l.unit_cost_cents / 100), receive: qty(Math.max(+l.quantity - +l.received_quantity, 0)) })) };
  }
  addPoLine() { const i = this.items()[0]; if (i) this.po!.lines.push({ item_id: i.id, quantity: '1', cost: String((+i.cost_cents * +i.units_per_purchase) / 100) }); }
  private poBody() {
    const p = this.po!;
    return { expected_on: p.expected ? new Date(p.expected + 'T12:00:00').toISOString() : null, notes: p.notes || null,
      lines: p.lines.map((l) => ({ item_id: l.item_id, quantity: String(l.quantity), unit_cost_cents: toCents(l.cost) })) };
  }
  async savePo() {
    const p = this.po!;
    try {
      const body = this.poBody();
      const saved = p.id
        ? await this.api.patch<PurchaseOrder>(`/inventory/purchase-orders/${p.id}`, p.status === 'draft' ? body : { expected_on: body.expected_on, notes: body.notes })
        : await this.api.post<PurchaseOrder>('/inventory/purchase-orders', { ...body, location_id: this.ctx.location()!.id, supplier_id: p.supplier_id });
      this.openPo(saved); this.toasts.success('Purchase order saved'); this.loadPos();
    } catch (e) { this.toasts.error(e); }
  }
  async poAction(a: 'send' | 'cancel') {
    try { const r = await this.api.post<PurchaseOrder>(`/inventory/purchase-orders/${this.po!.id}/${a}`); this.openPo(r); this.loadPos(); } catch (e) { this.toasts.error(e); }
  }
  async receivePo(close: boolean) {
    const p = this.po!;
    const lines = p.lines.filter((l) => l.id).map((l) => ({ line_id: l.id, quantity: String(l.receive || 0), unit_cost_cents: toCents(l.cost) }));
    try {
      const r = await this.api.post<PurchaseOrder>(`/inventory/purchase-orders/${p.id}/receive`, { lines, close });
      this.openPo(r); this.toasts.success('Received into stock'); this.reload();
    } catch (e) { this.toasts.error(e); }
  }

  // ----- recipes -----
  async openRecipe(productId: string) {
    const p = this.products().find((x) => x.id === productId);
    try {
      const r = await this.api.get<Recipe>(`/inventory/recipes/products/${productId}`);
      this.recipe = { kind: 'product', id: productId, title: p?.name ?? 'Product', variants: (p?.variants ?? []).filter((v) => v.id).map((v) => ({ id: v.id!, name: v.name })), lines: r.lines, cost: r.cost_cents };
      this.cdr.markForCheck();
    } catch (e) { this.toasts.error(e); }
  }
  async openModifierRecipe(g: ModifierGroup, id: string, name: string) {
    try {
      const r = await this.api.get<Recipe>(`/inventory/recipes/modifiers/${id}`);
      this.pickModifier = false;
      this.recipe = { kind: 'modifier', id, title: `${g.name}: ${name}`, variants: [], lines: r.lines, cost: r.cost_cents };
      this.cdr.markForCheck();
    } catch (e) { this.toasts.error(e); }
  }
  async saveRecipe() {
    const r = this.recipe!;
    const lines = r.lines.map((l) => ({ item_id: l.item_id, variant_id: r.kind === 'product' ? l.variant_id : null, quantity: String(l.quantity), unit: l.unit }));
    try {
      await this.api.put(`/inventory/recipes/${r.kind === 'product' ? 'products' : 'modifiers'}/${r.id}`, { lines });
      this.recipe = null; this.cdr.markForCheck(); this.toasts.success('Recipe saved'); this.loadCosts();
    } catch (e) { this.toasts.error(e); }
  }
}
