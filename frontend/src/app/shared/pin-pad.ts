import { Component, HostListener, input, output, signal } from '@angular/core';

@Component({
  selector: 'app-pin-pad',
  template: `
    <div class="pin-pad mx-auto">
      <div class="pin-dots d-flex justify-content-center gap-2 mb-3" [class.shake]="error()" aria-live="polite">
        @for (s of slots(); track $index) { <span class="dot" [class.filled]="$index < pin().length"></span> }
      </div>
      <div class="d-grid gap-2" style="grid-template-columns: repeat(3, 1fr)">
        @for (k of keys; track k) {
          <button type="button" class="btn btn-light btn-lg pin-key" [disabled]="busy()" (click)="press(k)">{{ k }}</button>
        }
        <button type="button" class="btn btn-outline-secondary btn-lg pin-key" [disabled]="busy()" (click)="clear()" aria-label="Clear">
          <i class="bi bi-x-lg"></i></button>
        <button type="button" class="btn btn-light btn-lg pin-key" [disabled]="busy()" (click)="press('0')">0</button>
        <button type="button" class="btn btn-primary btn-lg pin-key" [disabled]="busy() || pin().length < minLength()" (click)="submit()" aria-label="Enter">
          <i class="bi bi-arrow-right"></i></button>
      </div>
    </div>`,
  styles: `
    .pin-pad { max-width: 320px; }
    .pin-key { height: 64px; font-size: 1.5rem; }
    .dot { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--bs-secondary); }
    .dot.filled { background: var(--bs-primary); border-color: var(--bs-primary); }
    .shake { animation: shake .3s; }
    @keyframes shake { 25% { transform: translateX(-6px) } 75% { transform: translateX(6px) } }`,
})
export class PinPad {
  minLength = input(4);
  maxLength = input(8);
  busy = input(false);
  error = input(false);
  entered = output<string>();
  pin = signal('');
  keys = ['1', '2', '3', '4', '5', '6', '7', '8', '9'];
  slots = () => Array.from({ length: Math.max(this.minLength(), this.pin().length) });

  press(k: string) { if (this.pin().length < this.maxLength()) this.pin.update((p) => p + k); }
  clear() { this.pin.set(''); }
  submit() {
    if (this.pin().length >= this.minLength()) { this.entered.emit(this.pin()); this.pin.set(''); }
  }

  @HostListener('document:keydown', ['$event'])
  onKey(e: KeyboardEvent) {
    if ((e.target as HTMLElement)?.tagName === 'INPUT') return;
    if (/^\d$/.test(e.key)) this.press(e.key);
    else if (e.key === 'Backspace') this.pin.update((p) => p.slice(0, -1));
    else if (e.key === 'Enter') this.submit();
  }
}
