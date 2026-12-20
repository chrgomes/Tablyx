import { Component, computed, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api } from '../core/api';
import { Me } from '../core/models';
import { Modal } from './modal';
import { Toasts } from './toast';

/** "Send feedback" for beta testers (Phase 8a.1), in the admin app and on the POS. Goes to the Tablyx team only. */
@Component({
  selector: 'app-feedback-button',
  imports: [FormsModule, Modal],
  template: `
    @if (me()?.beta_until) {
      <button type="button" [class]="btnClass()" (click)="open.set(true)" data-testid="feedback-button" title="Send feedback to Tablyx">
        <i class="bi bi-chat-heart"></i><span class="d-none d-md-inline ms-1">Feedback</span></button>
    }
    @if (open()) {
      <app-modal title="Send feedback to Tablyx" (closed)="open.set(false)">
        <p class="small text-secondary">Thanks for testing Tablyx. Tell us what works, what is confusing or what is missing.
          The Tablyx team reads every message; your staff cannot see it.</p>
        <label class="form-label small" for="fbm">Your feedback</label>
        <textarea id="fbm" class="form-control" rows="5" [(ngModel)]="message" maxlength="4000" data-testid="feedback-message"></textarea>
        <div class="form-text">Sent with your name and this screen ({{ page() }}).</div>
        <div footer><button class="btn btn-outline-secondary" (click)="open.set(false)">Cancel</button>
          <button class="btn btn-brand" [disabled]="busy() || message.trim().length < 3" (click)="send()" data-testid="feedback-send">Send</button></div>
      </app-modal>
    }`,
})
export class FeedbackButton {
  private apis = inject(Api);
  private toasts = inject(Toasts);
  private router = inject(Router);
  me = input<Me | null>(null);
  scope = input<'admin' | 'pos'>('admin');
  btnClass = input('btn btn-sm btn-outline-light me-2');
  open = signal(false);
  busy = signal(false);
  message = '';
  page = computed(() => (this.open() ? this.router.url.split('?')[0] : ''));

  async send() {
    this.busy.set(true);
    try {
      await this.apis[this.scope()].post('/feedback', { message: this.message.trim(), page: this.page().slice(0, 300) });
      this.toasts.success('Thanks! Your feedback was sent to the Tablyx team.');
      this.message = '';
      this.open.set(false);
    } catch (e) { this.toasts.error(e); } finally { this.busy.set(false); }
  }
}
