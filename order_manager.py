"""
Order execution manager with timeout escalation.
- Phase 1 (0s): Limit at mid-price
- Phase 2 (15s): Aggressive limit (ask for BUY, bid for SELL)
- Phase 3 (30s): Market order
- Hard close: immediate market orders
Enhanced with comprehensive execution logging for debugging and monitoring.
"""

import logging
import time
from dataclasses import dataclass
from typing import Optional, Dict

import alpaca_trade_api as tradeapi

import config
from logging_config import (log_function_call, log_calculation, log_state_change, 
                            log_decision, log_execution_step)

logger = logging.getLogger(__name__)


@dataclass
class OrderTask:
    action: str  # 'BUY' or 'SELL'
    quantity: int  # positive number of contracts to transact in that direction
    contract: object
    trade: Optional[object] = None
    phase: int = 0  # 0=mid, 1=aggressive, 2=market
    created_ts: float = 0.0


class OrderManager:
    """Manages order placement and escalation policy for Alpaca."""

    def __init__(self, alpaca):
        self.alpaca = alpaca
        self.active_orders: Dict[int, OrderTask] = {}

    # ---------- Market Data Helpers ----------
    def _get_bid_ask_mid(self, symbol) -> Optional[tuple]:
        try:
            log_execution_step(logger, "Market Data Fetch", "Requesting latest quote", 
                             {"symbol": symbol})
            
            quote = self.alpaca.get_latest_quote(symbol)
            bid = float(quote.bid_price) if quote.bid_price else None
            ask = float(quote.ask_price) if quote.ask_price else None
            mid = None
            
            if bid is not None and ask is not None and bid > 0 and ask > 0:
                mid = (bid + ask) / 2
                log_calculation(logger, "Mid price calculation", 
                              {"bid": bid, "ask": ask}, 
                              f"{mid:.2f}")
                logger.debug(f"Market data retrieved: bid={bid:.2f}, ask={ask:.2f}, mid={mid:.2f}")
            else:
                logger.warning("⚠️ No valid market data available, using fallback pricing")
                mid = 3500.0
                bid = mid - 2.5
                ask = mid + 2.5
                log_decision(logger, "Market Data", "Valid quote received", False, 
                           {"fallback": True, "bid": bid, "ask": ask, "mid": mid})
            
            return bid, ask, mid
        except Exception as e:
            logger.error(f"❌ Error fetching market data: {e}")
            return None, None, None

    def _place_limit(self, symbol, action: str, qty: int, price: float):
        side = 'buy' if action.upper() == 'BUY' else 'sell'
        
        log_execution_step(logger, "Place Limit Order", "Submitting limit order to broker", 
                         {"symbol": symbol, "side": side, "qty": abs(qty), 
                          "limit_price": round(price, 2), "type": "limit"})
        
        try:
            order = self.alpaca.submit_order(
                symbol=symbol,
                qty=abs(qty),
                side=side,
                type='limit',
                time_in_force='gtc',
                limit_price=round(price, 2)
            )
            logger.info(f"✓ Limit order placed successfully: {side.upper()} {abs(qty)} {symbol} @ ${price:.2f} [ID: {order.id}]")
            log_calculation(logger, "Order placement result", 
                          {"order_id": order.id, "status": order.status}, 
                          "Success")
            return order
        except Exception as e:
            logger.error(f"❌ Error placing limit order: {e}")
            log_decision(logger, "Order Placement", "Limit order successful", False, 
                       {"error": str(e)})
            return None

    def _place_market(self, symbol, action: str, qty: int):
        side = 'buy' if action.upper() == 'BUY' else 'sell'
        
        log_execution_step(logger, "Place Market Order", "Submitting market order to broker", 
                         {"symbol": symbol, "side": side, "qty": abs(qty), "type": "market"})
        
        try:
            order = self.alpaca.submit_order(
                symbol=symbol,
                qty=abs(qty),
                side=side,
                type='market',
                time_in_force='gtc'
            )
            logger.info(f"✓ Market order placed successfully: {side.upper()} {abs(qty)} {symbol} [ID: {order.id}]")
            log_calculation(logger, "Order placement result", 
                          {"order_id": order.id, "status": order.status, "type": "market"}, 
                          "Success")
            return order
        except Exception as e:
            logger.error(f"❌ Error placing market order: {e}")
            log_decision(logger, "Order Placement", "Market order successful", False, 
                       {"error": str(e)})
            return None

    def _is_filled(self, order) -> bool:
        try:
            order_status = self.alpaca.get_order(order.id)
            return order_status.status == 'filled'
        except Exception:
            return False

    # ---------- Public API ----------
    def place_order(self, action: str, signed_qty: int, symbol: str) -> Optional[OrderTask]:
        """Place an aggressive limit order and return immediately."""
        log_execution_step(logger, "Place Order", "Initiating order placement workflow", 
                         {"symbol": symbol, "action": action, "signed_qty": signed_qty})
        
        if signed_qty == 0:
            logger.warning(f"[{symbol}] ⚠️ place_order called with zero quantity.")
            log_decision(logger, "Order Placement", "Quantity > 0", False, 
                       {"signed_qty": signed_qty})
            return None
        
        qty = abs(signed_qty)
        action = action.upper()

        bid, ask, mid = self._get_bid_ask_mid(symbol)
        if not mid:
            logger.error(f"[{symbol}] ❌ Could not get market data to place order.")
            return None

        # Place aggressive limit order to increase chance of fill
        price = ask if action == 'BUY' else bid
        if not price:
            logger.error(f"[{symbol}] ❌ Could not determine aggressive price (ask/bid).")
            log_decision(logger, "Price Determination", "Valid aggressive price available", False, 
                       {"action": action, "ask": ask, "bid": bid})
            return None

        log_calculation(logger, "Aggressive limit price selection", 
                      {"action": action, "bid": bid, "ask": ask}, 
                      f"${price:.2f} (using {'ask' if action == 'BUY' else 'bid'})")

        logger.info(f"📤 Placing {action} aggressive limit order for {qty} {symbol} @ ${price:.2f}")
        trade = self._place_limit(symbol, action, qty, price)

        if not trade:
            logger.error(f"[{symbol}] ❌ Order placement failed.")
            return None
            
        task = OrderTask(action=action, quantity=qty, contract=symbol, trade=trade, created_ts=time.time())
        self.active_orders[id(task)] = task
        logger.info(f"[{symbol}] ✓ Successfully placed order {trade.id}.")
        
        log_calculation(logger, "Order task created", 
                      {"order_id": trade.id, "action": action, "qty": qty, "task_id": id(task)}, 
                      "Order tracked in active_orders")
        
        return task

    def place_market_order(self, action: str, signed_qty: int, symbol: str) -> Optional[OrderTask]:
        """Place a market order immediately and return the task."""
        if signed_qty == 0:
            logger.warning(f"[{symbol}] place_market_order called with zero quantity.")
            return None
        
        qty = abs(signed_qty)
        action = action.upper()

        logger.info(f"Placing {action} MARKET order for {qty} {symbol}")
        trade = self._place_market(symbol, action, qty)

        if not trade:
            logger.error(f"[{symbol}] Market order placement failed.")
            return None
            
        task = OrderTask(action=action, quantity=qty, contract=symbol, trade=trade, created_ts=time.time())
        self.active_orders[id(task)] = task
        logger.info(f"[{symbol}] Successfully placed MARKET order {trade.id}.")
        return task

    def liquidate_all_positions(self) -> None:
        """Issue market orders to flatten all positions in the account."""
        try:
            positions = self.alpaca.list_positions()
            for pos in positions:
                qty = int(float(pos.qty))
                if qty == 0:
                    continue
                action = 'SELL' if qty > 0 else 'BUY'
                logger.info(f"Liquidating {qty} of {pos.symbol} via {action} MARKET")
                self._place_market(pos.symbol, action, abs(qty))
            time.sleep(1.0)
        except Exception as e:
            logger.error(f"Error liquidating positions: {e}")
