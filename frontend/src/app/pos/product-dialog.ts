import { Component, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { PosModifierGroup, PosProduct } from '../core/models';
import { Modal } from '../shared/modal';
import { MoneyPipe } from '../shared/money';
import { PosStore } from './pos-store';

export interface ItemChoice { product_id: string; variant_id: string | null; modifiers: { modifier_id: string }[]; quantity: number; notes: string | null; }

/** Product customisation: size, modifiers (enforcing min/max), quantity and kitchen notes. */
@Component({
  selector: 'app-product-dialog',
  imports: [Modal, MoneyPipe, FormsModule],
  template: `
    @let p = product();
    <app-modal [title]="p.name" size="lg" (closed)="cancel.emit()">
      @if (p.description) { <p class="text-secondary">{{ p.description }}</p> }
      @if (p.allergens.length) { <p class="small"><i class="bi bi-exclamation-triangle text-danger"></i> Contains: {{ p.allergens.join(', ') }}</p> }
      @if (p.variants.length) {
        <h3 class="h6">Size <span class="badge text-bg-warning">Required</span></h3>
        <div class="d-flex flex-wrap gap-2 mb-3">
          @for (v of p.variants; track v.id) {
            <button type="button" class="btn btn-lg opt" [class]="variantId() === v.id ? 'btn-primary' : 'btn-outline-primary'" (click)="variantId.set(v.id)">
              {{ v.name }}<div class="small">{{ v.price_cents | money }}</div></button>
          }
        </div>
      }
      @for (g of groups(); track g.id) {
        <h3 class="h6">{{ g.display_name || g.name }}
          <span class="badge" [class]="g.min_select ? (count(g) >= g.min_select ? 'text-bg-success' : 'text-bg-warning') : 'text-bg-light'">{{ rule(g) }}</span></h3>
        <div class="d-flex flex-wrap gap-2 mb-3">
          @for (m of g.modifiers; track m.id) {
            <button type="button" class="btn opt" [class]="selected().has(m.id) ? 'btn-primary' : 'btn-outline-secondary'" (click)="toggle(g, m.id)">
              {{ m.name }}@if (m.price_delta_cents) { <div class="small">{{ m.price_delta_cents > 0 ? '+' : '' }}{{ m.price_delta_cents | money }}</div> }</button>
          }
        </div>
      }
      <div class="row g-3 align-items-end">
        <div class="col-sm-5"><span class="form-label d-block">Quantity</span>
          <div class="input-group input-group-lg">
            <button type="button" class="btn btn-outline-secondary" (click)="qty.set(qty() > 1 ? qty() - 1 : 1)" aria-label="Decrease"><i class="bi bi-dash"></i></button>
            <span class="form-control text-center">{{ qty() }}</span>
            <button type="button" class="btn btn-outline-secondary" (click)="qty.set(qty() + 1)" aria-label="Increase"><i class="bi bi-plus"></i></button></div></div>
        <div class="col-sm-7"><label class="form-label" for="pn">Note for kitchen</label>
          <input id="pn" class="form-control form-control-lg" [(ngModel)]="notes" name="notes" maxlength="300" placeholder="e.g. no onions"></div>
      </div>
      <div footer class="w-100 d-flex align-items-center">
        @if (problem(); as why) { <span class="small text-danger me-auto">{{ why }}</span> } @else { <span class="me-auto"></span> }
        <button class="btn btn-secondary btn-lg" (click)="cancel.emit()">Cancel</button>
        <button class="btn btn-success btn-lg" [disabled]="!!problem()" (click)="add()" data-test="product-add">{{ addLabel() }} · {{ total() | money }}</button>
      </div>
    </app-modal>`,
  styles: `.opt { min-width: 110px; min-height: 56px; }`,
})
export class ProductDialog {
  private store = inject(PosStore);
  product = input.required<PosProduct>();
  /** Modifier groups for the product; defaults to the POS menu's (the ordering portal passes its own). */
  modGroups = input<PosModifierGroup[] | null>(null);
  /** Label of the confirm button ("Add" on the POS, "Add to order" on the portal). */
  addLabel = input('Add');
  added = output<ItemChoice>();
  cancel = output<void>();
  variantId = signal<string | null>(null);
  selected = signal<Set<string>>(new Set());
  qty = signal(1);
  notes = '';
  groups = computed(() => this.modGroups() ?? this.store.groupsFor(this.product()));

  ngOnInit() {
    const p = this.product();
    this.variantId.set(p.variants.find((v) => v.is_default)?.id ?? (p.variants.length === 1 ? p.variants[0].id : null));
    this.selected.set(new Set(this.groups().flatMap((g) => g.modifiers.filter((m) => m.is_default).map((m) => m.id))));
  }

  count(g: PosModifierGroup) { return g.modifiers.filter((m) => this.selected().has(m.id)).length; }
  rule(g: PosModifierGroup) {
    if (g.min_select && g.max_select === g.min_select) return `Choose ${g.min_select}`;
    if (g.min_select) return `Choose ${g.min_select}${g.max_select ? '–' + g.max_select : '+'}`;
    return g.max_select ? `Optional · up to ${g.max_select}` : 'Optional';
  }
  toggle(g: PosModifierGroup, id: string) {
    const s = new Set(this.selected());
    if (s.has(id)) s.delete(id);
    else {
      if (g.max_select === 1) g.modifiers.forEach((m) => s.delete(m.id));
      else if (g.max_select !== null && this.count(g) >= g.max_select) return;
      s.add(id);
    }
    this.selected.set(s);
  }
  problem = computed(() => {
    const p = this.product();
    if (p.variants.length && !this.variantId()) return 'Choose a size';
    for (const g of this.groups()) {
      const n = g.modifiers.filter((m) => this.selected().has(m.id)).length;
      if (n < g.min_select) return `${g.display_name || g.name}: choose ${g.min_select}`;
    }
    return null;
  });
  total = computed(() => {
    const p = this.product();
    const base = p.variants.find((v) => v.id === this.variantId())?.price_cents ?? p.price_cents;
    const mods = this.groups().flatMap((g) => g.modifiers).filter((m) => this.selected().has(m.id)).reduce((s, m) => s + m.price_delta_cents, 0);
    return Math.max(base + mods, 0) * this.qty();
  });
  add() {
    this.added.emit({ product_id: this.product().id, variant_id: this.variantId(), quantity: this.qty(), notes: this.notes.trim() || null,
      modifiers: [...this.selected()].map((modifier_id) => ({ modifier_id })) });
  }
}
