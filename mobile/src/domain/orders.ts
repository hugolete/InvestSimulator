// Mirrors api/services/orders.py (set_protection). The server computes the real trigger price.
import type { OrderType } from '@/api/types';

export const orderLabel: Record<OrderType, string> = {
  STOP_LOSS: 'Stop-loss',
  TAKE_PROFIT: 'Take-profit',
};

export const orderIcon: Record<OrderType, string> = {
  STOP_LOSS: '🛑',
  TAKE_PROFIT: '🎯',
};

export const validPercentage = (percentage: number) => percentage > 0 && percentage < 100;

export function triggerPrice(type: OrderType, price: number, percentage: number): number {
  const ratio = percentage / 100;
  return type === 'TAKE_PROFIT' ? price * (1 + ratio) : price * (1 - ratio);
}
