import { DatePipe, JsonPipe } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import { AuditEntry, Employee, Page } from '../../core/models';
import { Toasts } from '../../shared/toast';

@Component({
  selector: 'app-audit',
  imports: [DatePipe, JsonPipe, FormsModule],
  template: `
    <div class="d-flex align-items-center mb-3 gap-2">
      <h1 class="h3 me-auto mb-0">Audit log</h1>
      <input class="form-control w-auto" placeholder="Action prefix, e.g. order." [(ngModel)]="action" (keyup.enter)="offset = 0; load()" name="action">
    </div>
    <div class="card"><div class="table-responsive">
      <table class="table table-sm align-middle mb-0">
        <thead><tr><th>When</th><th>Action</th><th>By</th><th>Details</th></tr></thead>
        <tbody>@for (e of page().items; track e.id) {
          <tr><td class="small text-nowrap">{{ e.created_at | date: 'medium' }}</td><td><code>{{ e.action }}</code></td>
            <td class="small">{{ who(e) }}</td><td class="small text-secondary text-break">{{ e.data ? (e.data | json) : '' }}</td></tr>
        }</tbody>
      </table>
    </div></div>
    <div class="d-flex mt-2"><span class="small text-secondary me-auto">{{ page().total }} entries</span>
      <button class="btn btn-sm btn-outline-secondary me-1" [disabled]="offset === 0" (click)="offset = offset - 50; load()">Previous</button>
      <button class="btn btn-sm btn-outline-secondary" [disabled]="offset + 50 >= page().total" (click)="offset = offset + 50; load()">Next</button></div>`,
})
export class AuditPage implements OnInit {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  page = signal<Page<AuditEntry>>({ items: [], total: 0 });
  names = new Map<string, string>();
  action = ''; offset = 0;

  async ngOnInit() {
    try { (await this.api.get<Employee[]>('/employees', { include_inactive: true })).forEach((e) => this.names.set(e.id, `${e.first_name} ${e.last_name}`.trim())); } catch { /* optional */ }
    this.load();
  }
  who(e: AuditEntry) { return (e.actor_employee_id && this.names.get(e.actor_employee_id)) || (e.actor_device_id ? 'Terminal' : '—'); }
  async load() {
    try { this.page.set(await this.api.get<Page<AuditEntry>>('/audit-logs', { action: this.action, limit: 50, offset: this.offset })); } catch (e) { this.toasts.error(e); }
  }
}
