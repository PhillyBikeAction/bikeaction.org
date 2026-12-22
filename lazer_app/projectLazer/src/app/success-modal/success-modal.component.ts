import { Component, inject, ChangeDetectionStrategy } from '@angular/core';
import { ModalController } from '@ionic/angular';

@Component({
  selector: 'app-success-modal',
  templateUrl: './success-modal.component.html',
  styleUrls: ['./success-modal.component.scss'],
  changeDetection: ChangeDetectionStrategy.Eager,
  standalone: false,
})
export class SuccessModalComponent {
  private modalCtrl = inject(ModalController);


  cancel() {
    return this.modalCtrl.dismiss();
  }

  confirm() {
    this.modalCtrl.dismiss();
  }
}
