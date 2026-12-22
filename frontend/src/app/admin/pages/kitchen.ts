import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api } from '../../core/api';
import {
  Device, KitchenPrinter, KitchenRoute, KitchenSettings, KitchenStation, Menu, PrinterCommandSet, PrinterProtocol, PrinterSetup, PrintJob, Product,
  STATION_KINDS, StationKind,
} from '../../core/models';
import { Modal } from '../../shared/modal';
import { Toasts } from '../../shared/toast';
import { AdminContext } from '../admin-context';

type Tab = 'stations' | 'routing' | 'printers' | 'settings';
const INHERIT = '';
const SKIP = 'none';

/** Kitchen set-up for the selected location: stations, item routing, cloud printers and timers. */
@Component({
  selector: 'app-kitchen',
  imports: [FormsModule, Modal, DatePipe],
  template: `
    <div class="d-flex align-items-center mb-3">
      <h1 class="h3 me-auto mb-0">Kitchen · {{ ctx.location()?.name }}</h1>
    </div>
    <ul class="nav nav-tabs mb-3">
      @for (t of tabs; track t.key) {
        <li class="nav-item"><button class="nav-link" [class.active]="tab() === t.key" (click)="tab.set(t.key)" [attr.data-test]="'tab-' + t.key">
          <i class="bi me-1" [class]="t.icon"></i>{{ t.label }}</button></li>
      }
    </ul>

    @switch (tab()) {
      @case ('stations') {
        <div class="d-flex mb-2"><p class="text-secondary small me-auto mb-0">Each station gets its own tickets on the kitchen display and,
          optionally, its own printer. Items with no routing rule go to the default station.</p>
          <button class="btn btn-primary text-nowrap align-self-start" (click)="editStation()" data-test="add-station"><i class="bi bi-plus-lg me-1"></i>Add station</button></div>
        <div class="card"><div class="table-responsive"><table class="table align-middle mb-0">
          <thead><tr><th>Station</th><th>Type</th><th>Printer</th><th>Cup labels</th><th>Status</th><th></th></tr></thead>
          <tbody>
            @for (s of stations(); track s.id) {
              <tr [class.text-secondary]="!s.is_active">
                <td class="fw-semibold">@if (s.color) { <span class="swatch me-2" [style.background]="s.color"></span> }{{ s.name }}
                  @if (s.is_default) { <span class="badge text-bg-primary ms-1">Default</span> }</td>
                <td><i class="bi me-1" [class]="kindIcon(s.kind)"></i>{{ kindLabel(s.kind) }}</td>
                <td>{{ printerName(s.printer_id) }}</td>
                <td [attr.data-test]="'labels-' + s.name">{{ printerName(s.label_printer_id ?? null) }}</td>
                <td><span class="badge" [class]="s.is_active ? 'text-bg-success' : 'text-bg-secondary'">{{ s.is_active ? 'Active' : 'Off' }}</span></td>
                <td class="text-end text-nowrap">
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="editStation(s)" aria-label="Edit"><i class="bi bi-pencil"></i></button>
                  @if (!s.is_default) { <button class="btn btn-sm btn-outline-danger" (click)="deleteStation(s)" aria-label="Delete"><i class="bi bi-trash"></i></button> }
                </td>
              </tr>
            }
          </tbody>
        </table></div></div>
      }

      @case ('routing') {
        <p class="text-secondary small">Choose where each menu category is prepared. A product can override its category.
          "Not sent to kitchen" is for items staff hand out directly (e.g. bottled drinks).</p>
        <div class="card mb-3"><div class="table-responsive"><table class="table align-middle mb-0">
          <thead><tr><th>Category</th><th style="width: 260px">Prepared at</th></tr></thead>
          <tbody>
            @for (c of categories(); track c.id) {
              <tr>
                <td><button class="btn btn-link p-0 text-decoration-none" (click)="toggleCat(c.id)">
                  <i class="bi me-1" [class]="openCats().has(c.id) ? 'bi-chevron-down' : 'bi-chevron-right'"></i>{{ c.name }}</button>
                  <span class="text-secondary small"> · {{ c.menu }} · {{ c.product_ids.length }} items</span></td>
                <td><select class="form-select form-select-sm" [ngModel]="catRule()[c.id] ?? ''" (ngModelChange)="setCat(c.id, $event)" [attr.aria-label]="'Station for ' + c.name" [attr.data-test]="'route-' + c.name">
                  <option value="">Default ({{ defaultName() }})</option>
                  @for (s of activeStations(); track s.id) { @if (!s.is_default) { <option [value]="s.id">{{ s.name }}</option> } }
                  <option value="none">Not sent to kitchen</option></select></td>
              </tr>
              @if (openCats().has(c.id)) {
                @for (pid of c.product_ids; track pid) {
                  <tr class="table-light">
                    <td class="ps-5 small">{{ productName(pid) }}</td>
                    <td><select class="form-select form-select-sm" [ngModel]="prodRule()[pid] ?? ''" (ngModelChange)="setProd(pid, $event)" [attr.aria-label]="'Station for ' + productName(pid)">
                      <option value="">Same as category</option>
                      @for (s of activeStations(); track s.id) { <option [value]="s.id">{{ s.name }}</option> }
                      <option value="none">Not sent to kitchen</option></select></td>
                  </tr>
                }
              }
            } @empty { <tr><td colspan="2" class="text-secondary text-center py-4">No menu categories at this location yet</td></tr> }
          </tbody>
        </table></div></div>
        <button class="btn btn-primary" [disabled]="!dirty() || busy()" (click)="saveRoutes()" data-test="save-routes">Save routing</button>
        @if (dirty()) { <span class="ms-2 small text-warning">Unsaved changes</span> }
      }

      @case ('printers') {
        <div class="d-flex mb-2"><p class="text-secondary small me-auto mb-0"><strong>Network printers</strong> (wired or Wi-Fi) connect out to
          Tablyx over HTTPS, so nothing needs to be opened on the restaurant's network: <strong>Star CloudPRNT</strong> (mC-Print, TSP100IV…) and
          <strong>Epson Server Direct Print</strong> (TM-m30, TM-T88 with ePOS…). <strong>USB and Bluetooth printers</strong> print through a POS
          terminal or kitchen screen they are plugged into or paired with (Chrome or Edge; see the printer button on that screen).</p>
          <button class="btn btn-primary text-nowrap align-self-start" (click)="newPrinter()" data-test="add-printer"><i class="bi bi-plus-lg me-1"></i>Add printer</button></div>
        <div class="card"><div class="table-responsive"><table class="table align-middle mb-0">
          <thead><tr><th>Printer</th><th>Type</th><th>Connection</th><th>Queue</th><th></th></tr></thead>
          <tbody>
            @for (p of printers(); track p.id) {
              <tr [class.text-secondary]="!p.is_active">
                <td class="fw-semibold">{{ p.name }} <span class="small text-secondary">· {{ p.paper_width_mm }} mm</span>
                  <div class="small text-secondary">Stations: {{ stationsFor(p.id) || 'none' }}</div></td>
                <td>{{ protocolLabel(p.protocol) }}
                  @if (p.protocol === 'terminal') { <div class="small text-secondary">via {{ deviceName(p.relay_device_id) }} · {{ p.command_set === 'starprnt' ? 'StarPRNT' : 'ESC/POS' }}</div> }</td>
                <td>@if (!p.is_active) { <span class="badge text-bg-secondary">Off</span> }
                  @else if (p.online) { <span class="badge text-bg-success">Online</span> }
                  @else { <span class="badge text-bg-warning">{{ p.last_poll_at ? 'Offline' : 'Never connected' }}</span> }
                  @if (p.last_poll_at) { <div class="small text-secondary">{{ p.protocol === 'terminal' ? 'Last seen' : 'Last poll' }} {{ p.last_poll_at | date: 'short' }}@if (p.last_status) { · {{ p.last_status }} }</div> }</td>
                <td>{{ p.queued_jobs }}</td>
                <td class="text-end text-nowrap">
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="showJobs(p)">Jobs</button>
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="testPrint(p)" [disabled]="!p.is_active">Test print</button>
                  @if (p.protocol !== 'terminal') { <button class="btn btn-sm btn-outline-secondary me-1" (click)="rotate(p)">New password</button> }
                  @else { <button class="btn btn-sm btn-outline-secondary me-1" (click)="editRelay(p)">Change terminal</button> }
                  <button class="btn btn-sm btn-outline-secondary me-1" (click)="togglePrinter(p)">{{ p.is_active ? 'Turn off' : 'Turn on' }}</button>
                  <button class="btn btn-sm btn-outline-danger" (click)="deletePrinter(p)" aria-label="Delete"><i class="bi bi-trash"></i></button>
                </td>
              </tr>
            } @empty { <tr><td colspan="5" class="text-secondary text-center py-4">No printers. Kitchen displays work without them.</td></tr> }
          </tbody>
        </table></div></div>
      }

      @case ('settings') {
        @if (settings(); as s) {
          <form class="card" style="max-width: 560px" (ngSubmit)="saveSettings()">
            <div class="card-body row g-3">
              <div class="col-6"><label class="form-label" for="kw">Ticket turns amber after (min)</label>
                <input id="kw" type="number" min="1" max="240" class="form-control" name="warn" [(ngModel)]="s.warn_after_minutes"></div>
              <div class="col-6"><label class="form-label" for="kl">Ticket is late after (min)</label>
                <input id="kl" type="number" min="1" max="240" class="form-control" name="late" [(ngModel)]="s.late_after_minutes"></div>
              <div class="col-12"><div class="form-check form-switch">
                <input id="kn" class="form-check-input" type="checkbox" name="names" [(ngModel)]="s.board_show_names">
                <label class="form-check-label" for="kn">Show customers' first names on the pickup board</label></div>
                <div class="form-text">Off by default: the board is visible to everyone in the restaurant.</div></div>
              <div class="col-6"><label class="form-label" for="kc">Ready orders leave the board after (min)</label>
                <input id="kc" type="number" min="1" max="240" class="form-control" name="clear" [(ngModel)]="s.board_clear_minutes"></div>
            </div>
            <div class="card-footer text-end"><button class="btn btn-primary" [disabled]="busy()">Save</button></div>
          </form>
          <div class="card mt-3" style="max-width: 560px" data-test="bump-layout">
            <div class="card-body">
              <h2 class="h6"><i class="bi bi-keyboard me-1"></i>Bump bar layout</h2>
              @if (s.bump_keys) {
                <p class="small mb-2">All kitchen screens here use a <strong>shared layout</strong>, set by {{ s.bump_keys_updated_by }}
                  on {{ s.bump_keys_updated_at | date: 'MMM d, HH:mm' }}.</p>
              } @else {
                <p class="small mb-2">All kitchen screens here use the <strong>default layout</strong>.</p>
              }
              <p class="small text-secondary mb-2">To change it, open the keyboard button on any kitchen screen, set the keys, and choose
                <strong>Apply to all kitchen screens</strong>. A screen can still be given its own layout there.</p>
              @if (s.bump_keys) {
                <button class="btn btn-sm btn-outline-danger" (click)="resetKeys()" [disabled]="busy()">Reset every screen to the default layout</button>
              }
            </div>
          </div>
        }
      }
    }

    @if (station) {
      <app-modal [title]="station.id ? 'Edit station' : 'Add station'" (closed)="station = null">
        <form id="sf" class="row g-3" (ngSubmit)="saveStation()">
          <div class="col-8"><label class="form-label" for="sn">Name</label>
            <input id="sn" class="form-control" name="name" [(ngModel)]="station.name" required maxlength="60"></div>
          <div class="col-4"><label class="form-label" for="sc">Colour</label>
            <input id="sc" type="color" class="form-control form-control-color w-100" name="color" [(ngModel)]="station.color"></div>
          <div class="col-6"><label class="form-label" for="sk">Type</label>
            <select id="sk" class="form-select" name="kind" [(ngModel)]="station.kind">
              @for (k of kinds; track k.value) { <option [value]="k.value">{{ k.label }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="sp">Printer</label>
            <select id="sp" class="form-select" name="printer" [(ngModel)]="station.printer_id">
              <option [ngValue]="null">No printer</option>
              @for (p of printers(); track p.id) { <option [ngValue]="p.id">{{ p.name }}</option> }</select></div>
          <div class="col-6"><label class="form-label" for="sl">Cup labels</label>
            <select id="sl" class="form-select" name="labels" [(ngModel)]="station.label_printer_id" data-test="station-labels">
              <option [ngValue]="null">No labels</option>
              @for (p of printers(); track p.id) { <option [ngValue]="p.id">{{ p.name }}</option> }</select>
            <div class="form-text">A sticker for each cup this station makes: number, name, drink, size and options.</div></div>
          <div class="col-6"><label class="form-label" for="so">Order on screen</label>
            <input id="so" type="number" class="form-control" name="sort" [(ngModel)]="station.sort_order"></div>
          @if (station.id && !station.is_default) {
            <div class="col-6 d-flex align-items-end"><div class="form-check form-switch">
              <input id="sa" class="form-check-input" type="checkbox" name="active" [(ngModel)]="station.is_active">
              <label class="form-check-label" for="sa">Active</label></div></div>
          }
        </form>
        <div footer><button class="btn btn-secondary" (click)="station = null">Cancel</button><button class="btn btn-primary" form="sf" [disabled]="busy()">Save</button></div>
      </app-modal>
    }

    @if (printerForm) {
      <app-modal title="Add a printer" (closed)="printerForm = null">
        <form id="pf" class="row g-3" (ngSubmit)="createPrinter()">
          <div class="col-12"><label class="form-label" for="pn">Name</label>
            <input id="pn" class="form-control" name="name" [(ngModel)]="printerForm.name" required placeholder="e.g. Grill printer"></div>
          <div class="col-8"><label class="form-label" for="pp">Connection</label>
            <select id="pp" class="form-select" name="protocol" [(ngModel)]="printerForm.protocol">
              <optgroup label="Network (wired or Wi-Fi)"><option value="star_cloudprnt">Star CloudPRNT</option><option value="epson_sdp">Epson Server Direct Print</option></optgroup>
              <optgroup label="USB or Bluetooth"><option value="terminal">Via a POS or kitchen screen</option></optgroup></select></div>
          <div class="col-4"><label class="form-label" for="pw">Paper</label>
            <select id="pw" class="form-select" name="width" [(ngModel)]="printerForm.paper_width_mm">
              <option [ngValue]="80">80 mm</option><option [ngValue]="58">58 mm</option></select></div>
          @if (printerForm.protocol === 'terminal') {
            <div class="col-12"><label class="form-label" for="prd">Plugged into / paired with</label>
              <select id="prd" class="form-select" name="relay" [(ngModel)]="printerForm.relay_device_id" required>
                <option [ngValue]="null" disabled>Choose a terminal…</option>
                @for (d of relayDevices(); track d.id) { <option [ngValue]="d.id" [attr.data-device-id]="d.id">{{ d.name }} ({{ relayRole(d.role) }})</option> }</select>
              @if (!relayDevices().length) { <div class="form-text text-warning">No active POS terminal or kitchen screen at this location. Register one under Devices first.</div> }</div>
            <div class="col-12"><label class="form-label" for="pcs">Printer language</label>
              <select id="pcs" class="form-select" name="cs" [(ngModel)]="printerForm.command_set">
                <option value="escpos">ESC/POS (Epson and most other brands)</option><option value="starprnt">StarPRNT (Star printers)</option></select></div>
          }
        </form>
        <div footer><button class="btn btn-secondary" (click)="printerForm = null">Cancel</button><button class="btn btn-primary" form="pf" [disabled]="busy()">Add</button></div>
      </app-modal>
    }

    @if (relayEdit) {
      <app-modal [title]="'Change terminal · ' + relayEdit.printer.name" (closed)="relayEdit = null">
        <form id="rf" class="row g-3" (ngSubmit)="saveRelay()">
          <div class="col-12"><label class="form-label" for="rd">Plugged into / paired with</label>
            <select id="rd" class="form-select" name="relay" [(ngModel)]="relayEdit.relay_device_id">
              @for (d of relayDevices(); track d.id) { <option [ngValue]="d.id">{{ d.name }} ({{ relayRole(d.role) }})</option> }</select></div>
          <div class="col-12"><label class="form-label" for="rcs">Printer language</label>
            <select id="rcs" class="form-select" name="cs" [(ngModel)]="relayEdit.command_set">
              <option value="escpos">ESC/POS (Epson and most other brands)</option><option value="starprnt">StarPRNT (Star printers)</option></select></div>
        </form>
        <div footer><button class="btn btn-secondary" (click)="relayEdit = null">Cancel</button><button class="btn btn-primary" form="rf" [disabled]="busy()">Save</button></div>
      </app-modal>
    }

    @if (setup(); as su) {
      @if (su.printer.protocol === 'terminal') {
      <app-modal title="Connect the printer" (closed)="setup.set(null)">
        <ol class="small mb-2" data-test="printer-setup">
          <li>Plug the printer into <strong>{{ deviceName(su.printer.relay_device_id) }}</strong> with USB, or pair it over Bluetooth.</li>
          <li>On that terminal, open Tablyx in <strong>Chrome or Edge</strong> and tap the <i class="bi bi-printer"></i> printer button in the top bar.</li>
          <li>Choose <strong>{{ su.printer.name }}</strong> and how it is connected, then pick the printer in the browser's list and print a test page.</li>
        </ol>
        <p class="small text-secondary mb-0">The terminal remembers the printer and reconnects on its own. Tickets queue while that terminal is off or
          the Tablyx page is closed, and print when it comes back. iPad and iPhone browsers cannot reach USB or Bluetooth printers; use a network
          printer there. Then assign the printer to a station.</p>
        <div footer><button class="btn btn-primary" (click)="setup.set(null)">Done</button></div>
      </app-modal>
      } @else {
      <app-modal title="Printer connection details" (closed)="setup.set(null)">
        <div class="alert alert-warning small"><i class="bi bi-shield-lock me-1"></i>Copy the password now. It is shown only once;
          use "New password" if it is lost.</div>
        <p class="small">Open the printer's web configuration page (print a self-test page to find its IP address) and enter:</p>
        <dl class="row small mb-2" data-test="printer-setup">
          <dt class="col-4">{{ su.printer.protocol === 'star_cloudprnt' ? 'Server URL' : 'URL (Server Direct Print)' }}</dt><dd class="col-8"><code>{{ su.server_url }}</code></dd>
          <dt class="col-4">{{ su.printer.protocol === 'star_cloudprnt' ? 'Polling interval' : 'Interval' }}</dt><dd class="col-8">{{ su.poll_interval_seconds }} seconds</dd>
          <dt class="col-4">{{ su.printer.protocol === 'star_cloudprnt' ? 'User name' : 'ID' }}</dt><dd class="col-8"><code>{{ su.username }}</code></dd>
          <dt class="col-4">Password</dt><dd class="col-8"><code>{{ su.password }}</code></dd>
        </dl>
        <p class="small text-secondary mb-0">
          @if (su.printer.protocol === 'star_cloudprnt') { Star: CloudPRNT → enable, set the Server URL and polling interval, and turn on server authentication with the user name and password. }
          @else { Epson: Server Direct Print → enable, set ID, URL and Interval, and turn on authentication with the ID and password. }
          The server URL must be HTTPS in production. Then assign the printer to a station.</p>
        <div footer><button class="btn btn-primary" (click)="setup.set(null)">Done</button></div>
      </app-modal>
      }
    }

    @if (jobs(); as j) {
      <app-modal [title]="'Recent jobs · ' + j.printer.name" (closed)="jobs.set(null)">
        <table class="table table-sm small mb-0">
          <thead><tr><th>Time</th><th>Kind</th><th>Status</th><th>Tries</th><th>Result</th></tr></thead>
          <tbody>
            @for (x of j.rows; track x.id) {
              <tr><td>{{ x.created_at | date: 'short' }}</td><td>{{ x.kind }}</td>
                <td><span class="badge" [class]="jobClass(x.status)">{{ x.status }}</span></td><td>{{ x.attempts }}</td><td>{{ x.result }}</td></tr>
            } @empty { <tr><td colspan="5" class="text-secondary text-center">No jobs yet</td></tr> }
          </tbody>
        </table>
        <div footer><button class="btn btn-secondary" (click)="jobs.set(null)">Close</button></div>
      </app-modal>
    }`,
  styles: `.swatch { display: inline-block; width: .9rem; height: .9rem; border-radius: 50%; vertical-align: -1px; }`,
})
export class KitchenPage {
  private api = inject(Api).admin;
  private toasts = inject(Toasts);
  ctx = inject(AdminContext);
  tabs: { key: Tab; label: string; icon: string }[] = [
    { key: 'stations', label: 'Stations', icon: 'bi-grid-1x2' }, { key: 'routing', label: 'Routing', icon: 'bi-signpost-split' },
    { key: 'printers', label: 'Printers', icon: 'bi-printer' }, { key: 'settings', label: 'Timers & board', icon: 'bi-stopwatch' },
  ];
  kinds = STATION_KINDS;
  tab = signal<Tab>('stations');
  busy = signal(false);
  stations = signal<KitchenStation[]>([]);
  printers = signal<KitchenPrinter[]>([]);
  settings = signal<KitchenSettings | null>(null);
  menus = signal<Menu[]>([]);
  products = signal<Product[]>([]);
  catRule = signal<Record<string, string>>({});
  prodRule = signal<Record<string, string>>({});
  openCats = signal<Set<string>>(new Set());
  dirty = signal(false);
  setup = signal<PrinterSetup | null>(null);
  jobs = signal<{ printer: KitchenPrinter; rows: PrintJob[] } | null>(null);
  station: (Partial<KitchenStation> & { name: string; kind: StationKind; color: string; sort_order: number }) | null = null;
  printerForm: {
    name: string; protocol: PrinterProtocol; paper_width_mm: number; relay_device_id: string | null; command_set: PrinterCommandSet;
  } | null = null;
  relayEdit: { printer: KitchenPrinter; relay_device_id: string | null; command_set: PrinterCommandSet } | null = null;
  devices = signal<Device[]>([]);
  /** Terminals that can drive a USB / Bluetooth printer: active POS terminals and kitchen screens at this location. */
  relayDevices = computed(() => this.devices().filter((d) => d.status === 'active' && d.role !== 'display'));
  relayRole(r: string) { return ({ kds: 'kitchen screen', expo: 'expo screen', takeout: 'takeout screen' } as Record<string, string>)[r] ?? 'POS'; }

  activeStations = computed(() => this.stations().filter((s) => s.is_active));
  defaultName = computed(() => this.stations().find((s) => s.is_default)?.name ?? 'Kitchen');
  categories = computed(() => {
    const loc = this.ctx.location()?.id;
    return this.menus().filter((m) => loc && m.location_ids.includes(loc))
      .flatMap((m) => m.categories.map((c) => ({ ...c, menu: m.name })));
  });

  constructor() {
    effect(() => { const loc = this.ctx.location(); if (loc) this.load(loc.id); });
  }

  async load(locationId: string) {
    const rid = this.ctx.restaurant()?.id;
    try {
      const [st, pr, se, ro, me, pd] = await Promise.all([
        this.api.get<KitchenStation[]>('/kitchen-stations', { location_id: locationId }),
        this.api.get<KitchenPrinter[]>('/kitchen-printers', { location_id: locationId }),
        this.api.get<KitchenSettings>(`/locations/${locationId}/kitchen-settings`),
        this.api.get<KitchenRoute[]>(`/locations/${locationId}/kitchen-routes`),
        this.api.get<Menu[]>('/menus', { restaurant_id: rid }), this.api.get<Product[]>('/products', { restaurant_id: rid }),
      ]);
      // Device names are only needed for USB / Bluetooth printers; roles without devices.manage just see fewer names.
      this.api.get<Device[]>('/devices', { location_id: locationId }).then((d) => this.devices.set(d), () => this.devices.set([]));
      this.stations.set(st); this.printers.set(pr); this.settings.set(se); this.menus.set(me); this.products.set(pd);
      const cats: Record<string, string> = {}, prods: Record<string, string> = {};
      for (const r of ro) {
        const v = r.station_id ?? SKIP;
        if (r.category_id) cats[r.category_id] = v; else if (r.product_id) prods[r.product_id] = v;
      }
      this.catRule.set(cats); this.prodRule.set(prods); this.dirty.set(false);
    } catch (e) { this.toasts.error(e); }
  }
  private reload() { const loc = this.ctx.location(); if (loc) return this.load(loc.id); return Promise.resolve(); }

  kindLabel(k: StationKind) { return STATION_KINDS.find((x) => x.value === k)?.label ?? k; }
  kindIcon(k: StationKind) { return STATION_KINDS.find((x) => x.value === k)?.icon ?? 'bi-egg-fried'; }
  printerName(id: string | null) { return id ? this.printers().find((p) => p.id === id)?.name ?? '—' : '—'; }
  stationsFor(printerId: string) {
    return this.stations().filter((s) => s.printer_id === printerId || s.label_printer_id === printerId)
      .map((s) => s.label_printer_id === printerId && s.printer_id !== printerId ? `${s.name} (cup labels)` : s.name).join(', ');
  }
  productName(id: string) { return this.products().find((p) => p.id === id)?.name ?? '…'; }
  protocolLabel(p: PrinterProtocol) {
    return p === 'star_cloudprnt' ? 'Star CloudPRNT' : p === 'epson_sdp' ? 'Epson Server Direct Print' : 'USB / Bluetooth';
  }
  deviceName(id: string | null) { return (id && this.devices().find((d) => d.id === id)?.name) || 'a terminal'; }
  jobClass(s: string) { return { queued: 'text-bg-secondary', printing: 'text-bg-info', done: 'text-bg-success', failed: 'text-bg-danger' }[s] ?? ''; }

  // ---------- stations ----------
  editStation(s?: KitchenStation) {
    this.station = s ? { ...s, color: s.color ?? '#6c757d' }
      : { name: '', kind: 'general', color: '#6c757d', sort_order: this.stations().length, printer_id: null, label_printer_id: null, is_active: true };
  }
  async saveStation() {
    const s = this.station, loc = this.ctx.location();
    if (!s || !loc) return;
    this.busy.set(true);
    try {
      const body = { name: s.name, kind: s.kind, color: s.color, sort_order: s.sort_order, printer_id: s.printer_id ?? null,
        label_printer_id: s.label_printer_id ?? null };
      if (s.id) await this.api.patch(`/kitchen-stations/${s.id}`, s.is_default ? body : { ...body, is_active: s.is_active });
      else await this.api.post('/kitchen-stations', { ...body, location_id: loc.id });
      this.station = null;
      this.toasts.success('Station saved');
      await this.reload();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async deleteStation(s: KitchenStation) {
    if (!confirm(`Delete "${s.name}"? Its items go to ${this.defaultName()} and open tickets move there.`)) return;
    try { await this.api.delete(`/kitchen-stations/${s.id}`); await this.reload(); } catch (e) { this.toasts.error(e); }
  }

  // ---------- routing ----------
  toggleCat(id: string) { const s = new Set(this.openCats()); if (s.has(id)) s.delete(id); else s.add(id); this.openCats.set(s); }
  setCat(id: string, v: string) { this.catRule.update((r) => { const n = { ...r }; if (v === INHERIT) delete n[id]; else n[id] = v; return n; }); this.dirty.set(true); }
  setProd(id: string, v: string) { this.prodRule.update((r) => { const n = { ...r }; if (v === INHERIT) delete n[id]; else n[id] = v; return n; }); this.dirty.set(true); }
  async saveRoutes() {
    const loc = this.ctx.location();
    if (!loc) return;
    const sid = (v: string) => (v === SKIP ? null : v);
    const routes = [
      ...Object.entries(this.catRule()).map(([category_id, v]) => ({ category_id, station_id: sid(v) })),
      ...Object.entries(this.prodRule()).map(([product_id, v]) => ({ product_id, station_id: sid(v) })),
    ];
    this.busy.set(true);
    try {
      await this.api.put(`/locations/${loc.id}/kitchen-routes`, { routes });
      this.dirty.set(false);
      this.toasts.success('Routing saved');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }

  // ---------- printers ----------
  newPrinter() {
    this.printerForm = { name: '', protocol: 'star_cloudprnt', paper_width_mm: 80, relay_device_id: null, command_set: 'escpos' };
  }
  async createPrinter() {
    const loc = this.ctx.location();
    if (!this.printerForm || !loc) return;
    this.busy.set(true);
    try {
      const f = this.printerForm;
      const body = f.protocol === 'terminal' ? { ...f, location_id: loc.id }
        : { name: f.name, protocol: f.protocol, paper_width_mm: f.paper_width_mm, location_id: loc.id };
      this.setup.set(await this.api.post<PrinterSetup>('/kitchen-printers', body));
      this.printerForm = null;
      await this.reload();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async rotate(p: KitchenPrinter) {
    if (!confirm(`Create a new password for "${p.name}"? The printer stops printing until it is updated with the new one.`)) return;
    try { this.setup.set(await this.api.post<PrinterSetup>(`/kitchen-printers/${p.id}/rotate-secret`)); } catch (e) { this.toasts.error(e); }
  }
  editRelay(p: KitchenPrinter) { this.relayEdit = { printer: p, relay_device_id: p.relay_device_id, command_set: p.command_set }; }
  async saveRelay() {
    const r = this.relayEdit;
    if (!r) return;
    this.busy.set(true);
    try {
      await this.api.patch(`/kitchen-printers/${r.printer.id}`, { relay_device_id: r.relay_device_id, command_set: r.command_set });
      this.relayEdit = null; await this.reload();
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async testPrint(p: KitchenPrinter) {
    try { await this.api.post(`/kitchen-printers/${p.id}/test`); this.toasts.success(p.online ? 'Test page queued' : 'Test page queued; it prints when the printer connects'); await this.reload(); }
    catch (e) { this.toasts.error(e); }
  }
  async togglePrinter(p: KitchenPrinter) {
    try { await this.api.patch(`/kitchen-printers/${p.id}`, { is_active: !p.is_active }); await this.reload(); } catch (e) { this.toasts.error(e); }
  }
  async deletePrinter(p: KitchenPrinter) {
    if (!confirm(`Remove "${p.name}"? Stations using it will stop printing.`)) return;
    try { await this.api.delete(`/kitchen-printers/${p.id}`); await this.reload(); } catch (e) { this.toasts.error(e); }
  }
  async showJobs(p: KitchenPrinter) {
    try { this.jobs.set({ printer: p, rows: await this.api.get<PrintJob[]>(`/kitchen-printers/${p.id}/jobs`) }); } catch (e) { this.toasts.error(e); }
  }

  // ---------- settings ----------
  async resetKeys() {
    const s = this.settings();
    if (!s || !confirm('Put every kitchen screen at this location back on the default bump bar layout?')) return;
    this.busy.set(true);
    try {
      this.settings.set(await this.api.delete<KitchenSettings>(`/locations/${s.location_id}/kitchen-keys`));
      this.toasts.success('Kitchen screens are back on the default layout');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
  async saveSettings() {
    const s = this.settings();
    if (!s) return;
    this.busy.set(true);
    try {
      this.settings.set(await this.api.put<KitchenSettings>(`/locations/${s.location_id}/kitchen-settings`, {
        warn_after_minutes: s.warn_after_minutes, late_after_minutes: s.late_after_minutes,
        board_show_names: s.board_show_names, board_clear_minutes: s.board_clear_minutes,
      }));
      this.toasts.success('Kitchen settings saved');
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
