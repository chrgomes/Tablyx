import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import { Api } from './api';
import { LiveEvents } from './live-events';
import { Uuid } from './models';

/* eslint-disable @typescript-eslint/no-explicit-any */
// Web Serial, WebUSB and Web Bluetooth are not in TypeScript's DOM typings; they are reached through `any`.

export type Transport = 'usb' | 'serial' | 'bluetooth';
export interface RelayPrinter { id: Uuid; name: string; command_set: 'escpos' | 'starprnt'; paper_width_mm: number; is_active: boolean; queued_jobs: number; }
interface RelayJob { job_id: Uuid; kind: string; data_base64: string; }
interface Saved { transport: Transport; vendorId?: number; productId?: number; serialNumber?: string; baudRate?: number; btId?: string; btName?: string; }

/** An open connection to one printer. */
interface Link { transport: Transport; label: string; write(bytes: Uint8Array): Promise<void>; close(): Promise<void>; }

export interface PrinterState { printer: RelayPrinter; link: Link | null; error: string | null; printed: number; busy: boolean; }

// GATT services exposed by common Bluetooth Low Energy receipt printers (generic "printer" service,
// the widely used Microchip/ISSC transparent UART, and a common vendor service).
const BLE_SERVICES = ['000018f0-0000-1000-8000-00805f9b34fb', '49535343-fe7d-4ae5-8fa9-9fafd205e455',
  'e7810a71-73ae-499d-8c15-faa9aef0c3f2', '0000ff00-0000-1000-8000-00805f9b34fb'];

/** Relays print jobs from Tablyx to printers plugged into (USB) or paired with (Bluetooth) this
 *  terminal. Runs while the POS or kitchen screen is open. The first connection to a printer needs
 *  a tap (browsers only show the device picker after a user action); after that, USB and serial
 *  printers reconnect by themselves when the page reloads. */
@Injectable({ providedIn: 'root' })
export class PrintRelay {
  private api = inject(Api).anon;
  private live = inject(LiveEvents);
  readonly states = signal<PrinterState[]>([]);
  readonly support = {
    usb: typeof navigator !== 'undefined' && 'usb' in navigator,
    serial: typeof navigator !== 'undefined' && 'serial' in navigator,
    bluetooth: typeof navigator !== 'undefined' && 'bluetooth' in navigator,
  };
  readonly anyNeedsAttention = computed(() => this.states().some((s) => s.printer.is_active && !s.link));
  private started = false;
  private draining = new Set<string>();

  /** Start relaying for this terminal (idempotent). */
  async start(destroyRef: DestroyRef) {
    if (this.started) return;
    this.started = true;
    destroyRef.onDestroy(() => { this.started = false; this.states().forEach((s) => s.link?.close()); this.states.set([]); });
    await this.refresh();
    // Re-read the printer list too, so a printer added or moved in the back office appears without a reload.
    this.live.on('print', () => this.refresh(), destroyRef, 30_000);
    const beat = setInterval(() => this.heartbeat(), 45_000);
    destroyRef.onDestroy(() => clearInterval(beat));
    this.heartbeat();
  }

  private refreshing: Promise<void> | null = null;
  /** Load the printers attached to this terminal, reconnect remembered ones, and print what is queued. */
  refresh(): Promise<void> {
    this.refreshing ??= this.doRefresh().finally(() => (this.refreshing = null));
    return this.refreshing;
  }
  private async doRefresh() {
    let printers: RelayPrinter[];
    try {
      printers = await this.api.get<RelayPrinter[]>('/device-print/printers');
      localStorage.setItem('print.relay.printers', JSON.stringify(printers));
    } catch {
      // offline: reconnect the printers this terminal knew about, so offline sales can still print (quick service)
      if (this.states().length) return;
      try { printers = JSON.parse(localStorage.getItem('print.relay.printers') ?? '[]'); } catch { return; }
      if (!printers.length) return;
      this.states.set(printers.map((p) => ({ printer: p, link: null, error: null, printed: 0, busy: false })));
      for (const s of this.states()) await this.reconnect(s.printer.id);
      return;
    }
    const old = new Map(this.states().map((s) => [s.printer.id, s]));
    for (const [id, s] of old) if (!printers.some((p) => p.id === id)) s.link?.close();
    this.states.set(printers.map((p) => ({ ...(old.get(p.id) ?? { link: null, error: null, printed: 0, busy: false }), printer: p })));
    for (const s of this.states()) if (!s.link) await this.reconnect(s.printer.id);
    this.drainAll();
  }

  // ---------- connecting ----------
  /** Ask the browser for a device (must be called from a tap/click). */
  async connect(printerId: string, transport: Transport, baudRate = 9600) {
    this.patch(printerId, { error: null });
    try {
      let link: Link, saved: Saved;
      if (transport === 'serial') {
        const port = await (navigator as any).serial.requestPort();
        link = await openSerial(port, baudRate);
        const info = port.getInfo?.() ?? {};
        saved = { transport, vendorId: info.usbVendorId, productId: info.usbProductId, baudRate };
      } else if (transport === 'usb') {
        const dev = await (navigator as any).usb.requestDevice({ filters: [] });
        link = await openUsb(dev);
        saved = { transport, vendorId: dev.vendorId, productId: dev.productId, serialNumber: dev.serialNumber ?? undefined };
      } else {
        const dev = await (navigator as any).bluetooth.requestDevice({ acceptAllDevices: true, optionalServices: BLE_SERVICES });
        link = await openBle(dev);
        saved = { transport, btId: dev.id, btName: dev.name };
      }
      localStorage.setItem(this.key(printerId), JSON.stringify(saved));
      await this.attach(printerId, link);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (!/No .*selected|cancel/i.test(msg)) this.patch(printerId, { error: friendly(msg) });
    }
  }

  async disconnect(printerId: string) {
    const s = this.find(printerId);
    await s?.link?.close();
    localStorage.removeItem(this.key(printerId));
    this.patch(printerId, { link: null });
    this.report(printerId, false, 'Disconnected on the terminal');
  }

  /** Reopen a previously chosen printer without a picker, where the browser allows it. */
  private async reconnect(printerId: string) {
    const raw = localStorage.getItem(this.key(printerId));
    if (!raw) return;
    const saved = JSON.parse(raw) as Saved;
    try {
      let link: Link | null = null;
      if (saved.transport === 'serial' && this.support.serial) {
        const ports: any[] = await (navigator as any).serial.getPorts();
        const port = ports.find((p) => { const i = p.getInfo?.() ?? {}; return i.usbVendorId === saved.vendorId && i.usbProductId === saved.productId; }) ?? (ports.length === 1 ? ports[0] : null);
        if (port) link = await openSerial(port, saved.baudRate ?? 9600);
      } else if (saved.transport === 'usb' && this.support.usb) {
        const devs: any[] = await (navigator as any).usb.getDevices();
        const dev = devs.find((d) => d.vendorId === saved.vendorId && d.productId === saved.productId && (!saved.serialNumber || d.serialNumber === saved.serialNumber));
        if (dev) link = await openUsb(dev);
      } else if (saved.transport === 'bluetooth' && this.support.bluetooth && (navigator as any).bluetooth.getDevices) {
        const devs: any[] = await (navigator as any).bluetooth.getDevices();
        const dev = devs.find((d) => d.id === saved.btId);
        if (dev) link = await openBle(dev);
      }
      if (link) await this.attach(printerId, link);
      else this.patch(printerId, { error: saved.transport === 'bluetooth' ? `Tap Connect to reconnect ${saved.btName ?? 'the Bluetooth printer'}` : 'Printer not found: is it plugged in and switched on?' });
    } catch (e) {
      this.patch(printerId, { error: friendly(e instanceof Error ? e.message : String(e)) });
    }
  }

  private async attach(printerId: string, link: Link) {
    this.patch(printerId, { link, error: null });
    await this.report(printerId, true);
    this.drain(printerId);
  }

  // ---------- printing ----------
  drainAll() { this.states().forEach((s) => this.drain(s.printer.id)); }

  private async drain(printerId: string) {
    if (this.draining.has(printerId)) return;
    const s = this.find(printerId);
    if (!s?.link || !s.printer.is_active) return;
    this.draining.add(printerId);
    this.patch(printerId, { busy: true });
    try {
      for (let n = 0; n < 50; n++) {
        let job: RelayJob | null;
        try { job = await this.api.post<RelayJob | null>(`/device-print/printers/${printerId}/next`); } catch { break; }
        if (!job) break;
        const link = this.find(printerId)?.link;
        try {
          if (!link) throw new Error('Printer disconnected');
          await link.write(base64Bytes(job.data_base64));
          await this.api.post(`/device-print/jobs/${job.job_id}/result`, { ok: true }).catch(() => undefined);
          this.patch(printerId, { printed: (this.find(printerId)?.printed ?? 0) + 1, error: null });
        } catch (e) {
          const msg = friendly(e instanceof Error ? e.message : String(e));
          await this.api.post(`/device-print/jobs/${job.job_id}/result`, { ok: false, message: msg }).catch(() => undefined);
          await this.find(printerId)?.link?.close().catch(() => undefined);
          this.patch(printerId, { link: null, error: msg });
          this.report(printerId, false, msg);
          break;
        }
      }
    } finally {
      this.draining.delete(printerId);
      this.patch(printerId, { busy: false });
    }
  }

  /** Is this printer connected to this terminal right now? */
  isConnected(printerId: string): boolean { return !!this.find(printerId)?.link; }

  /** Send bytes made on this terminal (offline tickets and receipts) straight to a connected printer. */
  async printBytes(printerId: string, bytes: Uint8Array): Promise<boolean> {
    const link = this.find(printerId)?.link;
    if (!link) return false;
    try {
      await link.write(bytes);
      this.patch(printerId, { printed: (this.find(printerId)?.printed ?? 0) + 1, error: null });
      return true;
    } catch (e) {
      const msg = friendly(e instanceof Error ? e.message : String(e));
      await link.close().catch(() => undefined);
      this.patch(printerId, { link: null, error: msg });
      return false;
    }
  }

  /** Print a short page straight from this terminal to check the connection. */
  async testPage(printerId: string) {
    const s = this.find(printerId);
    if (!s?.link) return;
    const lines = ['TABLYX TEST', s.printer.name, new Date().toISOString().slice(0, 16).replace('T', ' ') + ' UTC', 'Connected to this terminal.'];
    const text = new TextEncoder().encode(lines.join('\n') + '\n\n\n');
    const bytes = s.printer.command_set === 'starprnt'
      ? concat([0x1b, 0x40], text, [0x1b, 0x64, 0x03])
      : concat([0x1b, 0x40], text, [0x1d, 0x56, 0x42, 0x00]);
    try { await s.link.write(bytes); } catch (e) { this.patch(printerId, { error: friendly(e instanceof Error ? e.message : String(e)) }); }
  }

  private heartbeat() { this.states().forEach((s) => this.report(s.printer.id, !!s.link, s.error ?? undefined)); }
  private report(printerId: string, connected: boolean, message?: string) {
    const link = this.find(printerId)?.link;
    const connection = link ? { usb: 'USB', serial: 'Serial', bluetooth: 'Bluetooth' }[link.transport] : undefined;
    return this.api.post(`/device-print/printers/${printerId}/status`, { connected, connection, message: message ?? null }).catch(() => undefined);
  }

  private key(id: string) { return `print.relay.${id}`; }
  private find(id: string) { return this.states().find((s) => s.printer.id === id); }
  private patch(id: string, p: Partial<PrinterState>) { this.states.update((all) => all.map((s) => (s.printer.id === id ? { ...s, ...p } : s))); }
}

// ---------- transports ----------
async function openSerial(port: any, baudRate: number): Promise<Link> {
  if (!port.writable) await port.open({ baudRate });
  return {
    transport: 'serial', label: 'Serial',
    async write(bytes) { const w = port.writable.getWriter(); try { await w.write(bytes); } finally { w.releaseLock(); } },
    async close() { try { await port.close(); } catch { /* already closed */ } },
  };
}

async function openUsb(dev: any): Promise<Link> {
  if (!dev.opened) await dev.open();
  if (dev.configuration === null) await dev.selectConfiguration(1);
  // Prefer the USB printer class (7), else any interface with a bulk OUT endpoint.
  const ifaces: any[] = dev.configuration.interfaces;
  const pick = (cls?: number) => {
    for (const i of ifaces) for (const alt of i.alternates) {
      if (cls !== undefined && alt.interfaceClass !== cls) continue;
      const ep = alt.endpoints.find((e: any) => e.direction === 'out' && e.type === 'bulk');
      if (ep) return { iface: i.interfaceNumber, alt: alt.alternateSetting, ep: ep.endpointNumber };
    }
    return null;
  };
  const found = pick(7) ?? pick();
  if (!found) throw new Error('This USB device has no printer interface');
  await dev.claimInterface(found.iface);
  if (found.alt) await dev.selectAlternateInterface(found.iface, found.alt);
  return {
    transport: 'usb', label: 'USB',
    async write(bytes) { for (let i = 0; i < bytes.length; i += 16384) await dev.transferOut(found.ep, bytes.slice(i, i + 16384)); },
    async close() { try { await dev.releaseInterface(found.iface); await dev.close(); } catch { /* already closed */ } },
  };
}

async function openBle(dev: any): Promise<Link> {
  const server = await dev.gatt.connect();
  let ch: any = null;
  for (const uuid of BLE_SERVICES) {
    let svc: any;
    try { svc = await server.getPrimaryService(uuid); } catch { continue; }
    for (const c of await svc.getCharacteristics()) {
      if (c.properties.writeWithoutResponse || c.properties.write) { ch = c; break; }
    }
    if (ch) break;
  }
  if (!ch) { server.disconnect(); throw new Error('This Bluetooth device does not offer a printer connection'); }
  const noResponse = ch.properties.writeWithoutResponse && ch.writeValueWithoutResponse;
  return {
    transport: 'bluetooth', label: 'Bluetooth',
    async write(bytes) {
      for (let i = 0; i < bytes.length; i += 100) {
        const chunk = bytes.slice(i, i + 100);
        if (noResponse) { await ch.writeValueWithoutResponse(chunk); await new Promise((r) => setTimeout(r, 15)); }
        else await ch.writeValue(chunk);
      }
    },
    async close() { try { dev.gatt.disconnect(); } catch { /* already closed */ } },
  };
}

function base64Bytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function concat(...parts: (number[] | Uint8Array)[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

function friendly(msg: string): string {
  if (/access denied|unable to claim|claimInterface/i.test(msg)) return 'The computer\'s own printer driver is using this USB printer. Connect it as Serial, or ask for help switching its driver.';
  if (/failed to open|port is already open/i.test(msg)) return 'Could not open the port: is another app using the printer?';
  if (/disconnected|device.*lost|NetworkError/i.test(msg)) return 'Printer disconnected: check power, cable or Bluetooth pairing.';
  return msg;
}
