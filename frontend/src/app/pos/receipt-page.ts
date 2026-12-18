import { Component, OnInit, inject, input, signal } from '@angular/core';
import { Location } from '@angular/common';
import { Api } from '../core/api';
import { Receipt } from '../core/models';
import { ReceiptView } from '../shared/receipt-view';
import { Toasts } from '../shared/toast';

@Component({
  selector: 'app-receipt-page',
  imports: [ReceiptView],
  styles: `@media print { .no-print { display: none !important; } }`,
  template: `
    <div class="p-3">
      <div class="d-flex gap-2 justify-content-center mb-3 no-print">
        <button class="btn btn-outline-secondary btn-lg" (click)="back()"><i class="bi bi-arrow-left me-1"></i>Back</button>
        <button class="btn btn-primary btn-lg" [disabled]="!receipt()" (click)="print()"><i class="bi bi-printer me-1"></i>Print</button>
      </div>
      <div class="shadow-sm mx-auto" style="width: fit-content"><app-receipt-view [receipt]="receipt()" /></div>
    </div>`,
})
export class ReceiptPage implements OnInit {
  private api = inject(Api).pos;
  private toasts = inject(Toasts);
  private location = inject(Location);
  id = input.required<string>();
  receipt = signal<Receipt | null>(null);

  async ngOnInit() {
    try { this.receipt.set(await this.api.get<Receipt>(`/orders/${this.id()}/receipt`)); } catch (e) { this.toasts.error(e); }
  }
  print() { window.print(); }
  back() { this.location.back(); }
}
