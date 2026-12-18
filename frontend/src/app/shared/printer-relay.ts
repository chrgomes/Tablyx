import { Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { PrintRelay, Transport } from '../core/print-relay';
import { Modal } from './modal';

/** Printer button for a POS or kitchen screen that drives USB / Bluetooth printers. Shows nothing
 *  when this terminal has no printers attached. The screen itself starts the relay (PrintRelay.start),
 *  so printing continues while this button is hidden, e.g. on the PIN lock screen. */
@Component({
  selector: 'app-printer-relay',
  imports: [Modal, FormsModule],
  template: `
    @if (relay.states().length) {
      <button class="btn position-relative" [class]="dark() ? 'btn-outline-light' : 'btn-outline-secondary'" (click)="open.set(true)"
              [attr.aria-label]="'Printers' + (relay.anyNeedsAttention() ? ' (not connected)' : '')" title="Printers" data-test="printer-relay">
        <i class="bi bi-printer"></i>
        @if (relay.anyNeedsAttention()) { <span class="position-absolute top-0 start-100 translate-middle p-1 bg-danger rounded-circle"></span> }
      </button>
    }
    @if (open()) {
      <app-modal title="Printers on this terminal" (closed)="open.set(false)">
        @for (s of relay.states(); track s.printer.id) {
          <div class="border rounded p-2 mb-2 text-body">
            <div class="d-flex align-items-center mb-1">
              <span class="fw-semibold me-auto">{{ s.printer.name }} <span class="small text-secondary">· {{ s.printer.command_set === 'starprnt' ? 'Star' : 'ESC/POS' }} · {{ s.printer.paper_width_mm }} mm</span></span>
              @if (!s.printer.is_active) { <span class="badge text-bg-secondary">Turned off</span> }
              @else if (s.link) { <span class="badge text-bg-success">Connected · {{ s.link.label }}</span> }
              @else { <span class="badge text-bg-warning">Not connected</span> }
            </div>
            @if (s.error) { <div class="small text-danger mb-1">{{ s.error }}</div> }
            @if (s.link) {
              <div class="small text-secondary mb-2">{{ s.printed }} printed since this screen opened@if (s.busy) { · printing… }</div>
              <button class="btn btn-sm btn-outline-secondary me-1" (click)="relay.testPage(s.printer.id)">Test page</button>
              <button class="btn btn-sm btn-outline-danger" (click)="relay.disconnect(s.printer.id)">Disconnect</button>
            } @else {
              <div class="d-flex flex-wrap gap-1 align-items-center">
                @if (relay.support.usb) { <button class="btn btn-sm btn-primary" (click)="connect(s.printer.id, 'usb')"><i class="bi bi-usb-symbol me-1"></i>USB</button> }
                @if (relay.support.serial) {
                  <button class="btn btn-sm btn-primary" (click)="connect(s.printer.id, 'serial')"><i class="bi bi-plug me-1"></i>Serial / paired Bluetooth</button>
                  <select class="form-select form-select-sm w-auto" [(ngModel)]="baud" aria-label="Serial speed">
                    @for (b of bauds; track b) { <option [ngValue]="b">{{ b }} baud</option> }</select>
                }
                @if (relay.support.bluetooth) { <button class="btn btn-sm btn-primary" (click)="connect(s.printer.id, 'bluetooth')"><i class="bi bi-bluetooth me-1"></i>Bluetooth LE</button> }
              </div>
            }
          </div>
        }
        @if (!relay.support.usb && !relay.support.serial && !relay.support.bluetooth) {
          <div class="alert alert-warning small mb-0">This browser cannot talk to USB or Bluetooth printers. Use Chrome or Edge on a
            Windows or Mac computer, or Chrome on Android for Bluetooth LE printers. On iPad and iPhone, use a cloud printer
            (Star CloudPRNT or Epson Server Direct Print) or wait for the native POS app.</div>
        } @else {
          <p class="small text-secondary mb-0">Keep this screen open: it sends the printer its tickets. USB and serial printers reconnect
            by themselves when the page reloads. For a Bluetooth printer that is paired with this computer in the system settings,
            choose <em>Serial / paired Bluetooth</em> and pick its Bluetooth port. Use <em>Bluetooth LE</em> for printers that
            support Bluetooth Low Energy (common on Android).</p>
        }
        <div footer><button class="btn btn-secondary" (click)="open.set(false)">Close</button></div>
      </app-modal>
    }`,
})
export class PrinterRelayButton {
  relay = inject(PrintRelay);
  dark = input(false);
  open = signal(false);
  bauds = [9600, 19200, 38400, 115200];
  baud = 9600;

  connect(id: string, t: Transport) { this.relay.connect(id, t, this.baud); }
}
