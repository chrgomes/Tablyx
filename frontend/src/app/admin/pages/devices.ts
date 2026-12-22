import { DatePipe } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api, ApiError } from '../../core/api';
import { detectCapabilities } from '../../core/device-info';
import { CurrentDevice, Device, DeviceRole, Reader } from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

@Component({
  selector: 'app-devices',
  imports: [FormsModule, Modal, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Devices</h1>
      @if (!current()) { <button class="btn btn-primary" (click)="startRegister()"><i class="bi bi-plus-lg me-1"></i>Register this device</button> }
    </div>
    @if (current(); as c) {
      <div class="alert alert-success d-flex align-items-center">
        <i class="bi bi-check-circle-fill me-2"></i>
        <div class="me-auto">This browser is registered as <strong>{{ c.device.name }}</strong> at {{ c.location_name }}.</div>
        <button class="btn btn-sm btn-success" (click)="router.navigateByUrl(openUrl(c.device.role))">Open {{ roleLabel(c.device.role) }}</button>
      </div>
    }
    <div class="card"><div class="table-responsive">
      <table class="table align-middle mb-0">
        <thead><tr><th>Name</th><th>Use</th><th>Location</th><th>Device</th><th>Capabilities</th><th>Card reader</th><th>Last seen</th><th>Status</th><th></th></tr></thead>
        <tbody>
          @for (d of devices(); track d.id) {
            <tr [class.text-secondary]="d.status !== 'active'">
              <td class="fw-semibold">{{ d.name }} @if (d.id === current()?.device?.id) { <span class="badge text-bg-primary">This device</span> }</td>
              <td><span class="badge text-bg-light border"><i class="bi me-1" [class]="roleIcon(d.role)"></i>{{ roleLabel(d.role) }}</span></td>
              <td>{{ ctx.locationName(d.location_id) }}</td>
              <td class="small"><i class="bi me-1" [class]="icon(d)"></i>{{ d.os_name ?? 'Unknown' }} {{ d.os_version }}<br>
                <span class="text-secondary">{{ d.browser_name }} {{ d.browser_version }} · app {{ d.app_version ?? '?' }}</span></td>
              <td class="small">
                <span class="badge" [class]="d.payment_sdk_available ? 'text-bg-success' : 'text-bg-light'">Payment SDK</span>
                <span class="badge ms-1" [class]="d.nfc_available ? 'text-bg-success' : 'text-bg-light'">Tap to Pay</span>
                <span class="badge ms-1" [class]="d.printer_compatible ? 'text-bg-success' : 'text-bg-light'">Printer</span></td>
              <td class="small">
                @if (d.role === 'pos' && readersAt(d.location_id).length && d.status === 'active') {
                  <select class="form-select form-select-sm" [ngModel]="d.default_reader_id ?? ''" (ngModelChange)="setReader(d, $event)" [attr.aria-label]="'Card reader for ' + d.name">
                    <option value="">None</option>
                    @for (r of readersAt(d.location_id); track r.id) { <option [value]="r.id">{{ r.label }}</option> }</select>
                } @else if (d.role !== 'customer_display') { — }
                @if (d.role === 'pos' && d.status === 'active' && offlineAt(d.location_id)) {
                  <div class="form-check form-switch mt-1 mb-0" [title]="'Sells cash orders on this tablet when the internet is down. One tablet per location.'">
                    <input class="form-check-input" type="checkbox" role="switch" [id]="'off-' + d.id" [checked]="!!d.offline_enabled" (change)="setOffline(d, $any($event.target).checked)" [attr.data-test]="'offline-' + d.name">
                    <label class="form-check-label" [for]="'off-' + d.id">Offline tablet</label></div>
                }
                @if (d.role === 'customer_display' && d.status !== 'revoked') {
                  <label class="form-label small text-secondary mb-0" [for]="'pair-' + d.id">Shows the order of</label>
                  <select class="form-select form-select-sm" style="min-width: 9rem" [id]="'pair-' + d.id" [ngModel]="d.paired_pos_id ?? ''" (ngModelChange)="pair(d, $event)" [attr.data-test]="'pair-' + d.name">
                    <option value="">Not paired</option>
                    @for (p of posAt(d.location_id); track p.id) { <option [value]="p.id">{{ p.name }}</option> }</select>
                }</td>
              <td class="small">{{ d.last_seen_at ? (d.last_seen_at | date: 'short') : '—' }}</td>
              <td><span class="badge" [class]="d.status === 'active' ? 'text-bg-success' : d.status === 'disabled' ? 'text-bg-warning' : 'text-bg-danger'">{{ d.status }}</span></td>
              <td class="text-end text-nowrap">
                @if (d.status !== 'revoked') {
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="rename(d)" aria-label="Rename"><i class="bi bi-pencil"></i></button>
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="toggle(d)">{{ d.status === 'active' ? 'Disable' : 'Enable' }}</button>
                  <button class="btn btn-sm btn-outline-danger" (click)="revoke(d)">Revoke</button>
                }
              </td>
            </tr>
          } @empty { <tr><td colspan="9" class="text-center text-secondary py-4">No devices registered yet</td></tr> }
        </tbody>
      </table>
    </div></div>
    <p class="small text-secondary mt-3">Card payments go to the terminal's card reader (Stripe smart readers, added on the Payments page).
      Tap to Pay on iPhone/Android needs the native POS app. Web browsers cannot accept payment cards over NFC.</p>

    @if (reg) {
      <app-modal title="Register this device" (closed)="reg = null">
        <form id="dr" class="row g-3" (ngSubmit)="register()">
          <div class="col-12"><span class="form-label d-block">Use this device as</span>
            <div class="d-grid gap-2" style="grid-template-columns: repeat(2, 1fr)">
              @for (r of roles; track r.value) {
                <button type="button" class="btn text-start" [class]="reg.role === r.value ? 'btn-primary' : 'btn-outline-secondary'" (click)="reg.role = r.value" [attr.data-test]="'role-' + r.value">
                  <i class="bi d-block fs-4" [class]="r.icon"></i><span class="fw-semibold">{{ r.label }}</span>
                  <span class="d-block small" [class.text-secondary]="reg.role !== r.value">{{ r.hint }}</span></button>
              }
            </div></div>
          <div class="col-12"><label class="form-label" for="dn">Name</label>
            <input id="dn" class="form-control" name="name" [(ngModel)]="reg.name" required placeholder="e.g. Front counter iPad, Grill screen"></div>
          <div class="col-12"><label class="form-label" for="dl">Location</label>
            <select id="dl" class="form-select" name="loc" [(ngModel)]="reg.location_id">
              @for (l of ctx.locations(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }</select></div>
          <div class="col-12 small text-secondary">Detected: {{ caps.category }} · {{ caps.os_name }} {{ caps.os_version }} · {{ caps.browser_name }}</div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="reg = null">Cancel</button><button class="btn btn-primary" form="dr">Register</button></div>
      </app-modal>
    }`,
})
export class DevicesPage implements OnInit {
  private api = inject(Api);
  private toasts = inject(Toasts);
  router = inject(Router);
  ctx = inject(AdminContext);
  devices = signal<Device[]>([]);
  current = signal<CurrentDevice | null>(null);
  caps = detectCapabilities();
  reg: { name: string; location_id: string; role: DeviceRole } | null = null;
  roles: { value: DeviceRole; label: string; icon: string; hint: string }[] = [
    { value: 'pos', label: 'POS terminal', icon: 'bi-tablet-landscape', hint: 'Staff sign in with a PIN' },
    { value: 'kds', label: 'Kitchen display', icon: 'bi-display', hint: 'Tickets by station on the line, no PIN' },
    { value: 'expo', label: 'Expo display', icon: 'bi-grid-3x3-gap', hint: 'Whole orders and hand-off, no PIN' },
    { value: 'takeout', label: 'Takeout display', icon: 'bi-bag', hint: 'Pickup and delivery orders, hand-off, no PIN' },
    { value: 'display', label: 'Pickup board', icon: 'bi-tv', hint: 'Customer-facing, read-only' },
    { value: 'customer_display', label: 'Customer display', icon: 'bi-person-video2', hint: 'Faces the customer at the counter: shows a POS terminal\'s order and total' },
  ];
  roleLabel(r: DeviceRole) { return this.roles.find((x) => x.value === r)?.label ?? r; }
  roleIcon(r: DeviceRole) { return this.roles.find((x) => x.value === r)?.icon ?? 'bi-question'; }
  openUrl(r: DeviceRole) { return r === 'kds' ? '/kds' : r === 'expo' ? '/expo' : r === 'takeout' ? '/takeout' : r === 'display' ? '/board' : r === 'customer_display' ? '/display' : '/pos'; }
  readers = signal<Reader[]>([]);
  readersAt(loc: string) { return this.readers().filter((r) => r.location_id === loc); }
  async setReader(d: Device, readerId: string) {
    try {
      await this.api.admin.put(`/devices/${d.id}/default-reader`, { reader_id: readerId || null });
      this.toasts.success(`${d.name} will use ${this.readers().find((r) => r.id === readerId)?.label ?? 'no reader'}`);
      await this.load();
    } catch (e) { this.toasts.error(e); }
  }

  ngOnInit() { this.load(); }

  async load() {
    try {
      this.devices.set(await this.api.admin.get<Device[]>('/devices'));
      this.readers.set(await this.api.admin.get<Reader[]>('/readers').catch(() => []));
      this.current.set(await this.api.anon.get<CurrentDevice>('/devices/current').catch((e) => {
        if (e instanceof ApiError && e.status === 401) return null; throw e;
      }));
    } catch (e) { this.toasts.error(e); }
  }

  icon(d: Device) { return { phone: 'bi-phone', tablet: 'bi-tablet', desktop: 'bi-pc-display', laptop: 'bi-laptop', unknown: 'bi-question-circle' }[d.category]; }

  startRegister() { this.reg = { name: '', location_id: this.ctx.location()?.id ?? '', role: 'pos' }; }

  async register() {
    if (!this.reg) return;
    try {
      await this.api.admin.post('/devices/register', { ...this.reg, capabilities: this.caps });
      this.reg = null;
      this.toasts.success('Device registered');
      await this.load();
    } catch (e) { this.toasts.error(e); }
  }

  offlineAt(locationId: string) { const l = this.ctx.locations().find((x) => x.id === locationId); return !!l?.offline_cash && !!l?.counter_mode; }

  posAt(locationId: string) { return this.devices().filter((x) => x.role === 'pos' && x.status === 'active' && x.location_id === locationId); }
  async pair(d: Device, posId: string) {
    try { await this.api.admin.patch(`/devices/${d.id}`, posId ? { paired_pos_id: posId } : { unpair: true }); await this.load(); }
    catch (e) { this.toasts.error(e); await this.load(); }
  }

  async setOffline(d: Device, on: boolean) {
    const other = on && this.devices().find((x) => x.id !== d.id && x.location_id === d.location_id && x.offline_enabled);
    if (other && !confirm(`"${other.name}" is the offline tablet now. Use "${d.name}" instead? Orders not yet uploaded from "${other.name}" are still accepted when it reconnects.`)) { await this.load(); return; }
    try { await this.api.admin.patch(`/devices/${d.id}`, { offline_enabled: on }); await this.load(); } catch (e) { this.toasts.error(e); await this.load(); }
  }

  async rename(d: Device) {
    const name = prompt('Terminal name', d.name);
    if (!name || name === d.name) return;
    try { await this.api.admin.patch(`/devices/${d.id}`, { name }); await this.load(); } catch (e) { this.toasts.error(e); }
  }
  async toggle(d: Device) {
    try { await this.api.admin.patch(`/devices/${d.id}`, { status: d.status === 'active' ? 'disabled' : 'active' }); await this.load(); }
    catch (e) { this.toasts.error(e); }
  }
  async revoke(d: Device) {
    if (!confirm(`Revoke "${d.name}"? It will need to be registered again.`)) return;
    try { await this.api.admin.post(`/devices/${d.id}/revoke`); await this.load(); } catch (e) { this.toasts.error(e); }
  }
}
