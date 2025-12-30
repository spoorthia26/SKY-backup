"""
State management for the trading bot.
Tracks net position using a finite state machine and enforces grid rules.
Enhanced with comprehensive execution logging for debugging and monitoring.
"""

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Literal

import config
from logging_config import (log_function_call, log_calculation, log_state_change, 
                            log_decision, log_execution_step)

logger = logging.getLogger(__name__)


class BotState(str, Enum):
    FLAT = 'FLAT'
    LONG_1 = 'LONG_1'     # Net +max_shares
    SHORT_1 = 'SHORT_1'   # Net -max_shares


Signal = Literal['BUY', 'SELL', 'HOLD']


@dataclass
class PositionSnapshot:
    state: BotState
    quantity: int  # positive for long, negative for short, 0 for flat
    entry_price: Optional[float]  # average entry price for current net exposure


class StateManager:
    """Finite state machine for grid trading.

    Grid policy (signal-driven):
    - FLAT + BUY -> place max_shares (becomes LONG_1)
    - FLAT + SELL -> place max_shares (becomes SHORT_1)
    - LONG_1 + SELL -> place 2 * max_shares (becomes SHORT_1)
    - SHORT_1 + BUY -> place 2 * max_shares (becomes LONG_1)
    - Otherwise HOLD / no trade
    """

    def __init__(self, symbol: str = 'UNKNOWN'):
        self.symbol = symbol
        self.state: BotState = BotState.FLAT
        self.net_quantity: int = 0
        self.entry_price: Optional[float] = None
        self.pending_order_id: Optional[str] = None
        self.pending_order_ts: Optional[float] = None
        self.last_signal: Optional[Signal] = None
        # Get max shares for this symbol
        self.max_shares: int = config.SYMBOL_MAX_SHARES.get(symbol, config.DEFAULT_MAX_SHARES)
        logger.info(f"[{self.symbol}] StateManager initialized with max_shares={self.max_shares}")

    # -------- Query Methods --------
    def get_snapshot(self) -> PositionSnapshot:
        return PositionSnapshot(self.state, self.net_quantity, self.entry_price)

    def can_trade(self, signal: Signal) -> bool:
        log_execution_step(logger, "Can Trade Check", "Evaluating if trade is allowed", 
                         {"symbol": self.symbol, "signal": signal, "current_state": self.state.value, 
                          "pending_order": self.pending_order_id is not None})
        
        if self.pending_order_id:
            log_decision(logger, "Trade Permission", "No pending order exists", False, 
                       {"pending_order_id": self.pending_order_id})
            return False
        
        if signal == 'HOLD':
            log_decision(logger, "Trade Permission", "Signal is not HOLD", False, 
                       {"signal": signal})
            return False
        
        # Use direct Enum comparison for robustness
        can_trade_result = False
        reason = ""
        
        if self.state == BotState.FLAT:
            can_trade_result = True
            reason = "FLAT state allows entry in either direction"
        elif self.state == BotState.LONG_1 and signal == 'SELL':
            can_trade_result = True
            reason = "LONG_1 state allows reversal to SHORT via SELL"
        elif self.state == BotState.SHORT_1 and signal == 'BUY':
            can_trade_result = True
            reason = "SHORT_1 state allows reversal to LONG via BUY"
        else:
            reason = f"State {self.state.value} does not allow {signal} signal"
        
        log_decision(logger, "Trade Permission", f"Can execute {signal} from {self.state.value}", 
                   can_trade_result, {"reason": reason})
        
        return can_trade_result

    def get_next_order_quantity(self, signal: Signal) -> int:
        """Return the quantity to place given the current state and signal.
        Positive = buy quantity; negative = sell quantity.
        """
        log_execution_step(logger, "Calculate Order Quantity", "Determining order quantity for signal", 
                         {"symbol": self.symbol, "signal": signal, "current_state": self.state.value})
        
        if not self.can_trade(signal):
            log_decision(logger, "Order Quantity", "Trade allowed", False, 
                       {"signal": signal, "state": self.state.value})
            return 0
        
        quantity = 0
        calculation_logic = ""
        
        if self.state == BotState.FLAT:
            quantity = self.max_shares if signal == 'BUY' else -self.max_shares
            calculation_logic = f"FLAT → {signal}: {abs(quantity)} shares"
        elif self.state == BotState.LONG_1 and signal == 'SELL':
            quantity = -2 * self.max_shares
            calculation_logic = f"LONG_1 → SELL reversal: {abs(quantity)} shares"
        elif self.state == BotState.SHORT_1 and signal == 'BUY':
            quantity = 2 * self.max_shares
            calculation_logic = f"SHORT_1 → BUY reversal: {abs(quantity)} shares"
        
        log_calculation(logger, "Order Quantity Calculation", 
                      {"state": self.state.value, "signal": signal, "max_shares": self.max_shares, 
                       "logic": calculation_logic}, 
                      f"{quantity:+d} shares")
        
        return quantity

    # -------- Mutation Methods --------
    def update_state_after_fill(self, avg_fill_price: float, filled_quantity: int):
        """Apply a filled order to the FSM.

        Args:
            avg_fill_price: average execution price of the order
            filled_quantity: signed quantity (positive for buy, negative for sell)
        """
        log_execution_step(logger, "Update State After Fill", "Processing order fill", 
                         {"symbol": self.symbol, "fill_price": avg_fill_price, 
                          "fill_qty": filled_quantity, "old_state": self.state.value, 
                          "old_net_qty": self.net_quantity})
        
        if filled_quantity == 0:
            logger.warning(f"[{self.symbol}] update_state_after_fill called with zero quantity")
            return

        # Calculate new net position
        new_net = self.net_quantity + filled_quantity
        log_calculation(logger, "New net position", 
                      {"old_net": self.net_quantity, "filled": filled_quantity}, 
                      new_net)
        
        # Validate position limits
        if abs(new_net) > self.max_shares:
            logger.error(
                f"[{self.symbol}] ❌ State violation: net {new_net} exceeds max {self.max_shares}. Ignoring fill application."
            )
            log_decision(logger, "Position Validation", f"abs(net={new_net}) <= max_shares={self.max_shares}", 
                       False, {"violation": f"{abs(new_net)} > {self.max_shares}"})
            return

        # Update average entry price for net exposure
        old_entry_price = self.entry_price
        entry_calc_details = {}
        
        if self.net_quantity == 0:
            # Opening a new net position
            self.entry_price = avg_fill_price
            entry_calc_details = {"scenario": "Opening new position", "entry_price": avg_fill_price}
        elif (self.net_quantity > 0 and filled_quantity > 0) or (self.net_quantity < 0 and filled_quantity < 0):
            # Adding in same direction: weighted average
            total_qty = abs(self.net_quantity) + abs(filled_quantity)
            if total_qty != 0:
                weight_existing = abs(self.net_quantity) / total_qty
                weight_new = abs(filled_quantity) / total_qty
                old_price = self.entry_price or avg_fill_price
                self.entry_price = old_price * weight_existing + avg_fill_price * weight_new
                entry_calc_details = {
                    "scenario": "Adding to position",
                    "weight_existing": f"{weight_existing:.4f}",
                    "weight_new": f"{weight_new:.4f}",
                    "old_price": old_price,
                    "new_fill": avg_fill_price,
                    "weighted_avg": self.entry_price
                }
        else:
            # Reducing/reversing: if crossing through zero, set new entry to avg_fill_price for new side
            if new_net == 0:
                self.entry_price = None
                entry_calc_details = {"scenario": "Position closed", "entry_price": None}
            else:
                self.entry_price = avg_fill_price
                entry_calc_details = {"scenario": "Reversing position", "entry_price": avg_fill_price}
        
        log_calculation(logger, "Entry price update", entry_calc_details, self.entry_price)

        # Commit net
        self.net_quantity = new_net

        # Update state based on net
        old_state = self.state
        if self.net_quantity == 0:
            self.state = BotState.FLAT
        elif self.net_quantity == self.max_shares:
            self.state = BotState.LONG_1
        elif self.net_quantity == -self.max_shares:
            self.state = BotState.SHORT_1
        else:
            # Partial position or unexpected state
            logger.warning(f"[{self.symbol}] ⚠️ Unexpected net position {self.net_quantity}, expected ±{self.max_shares} or 0")

        log_state_change(logger, f"StateManager[{self.symbol}]", old_state.value, self.state.value, 
                       f"Order fill: {filled_quantity:+d} @ {avg_fill_price:.2f}")
        logger.info(f"[{self.symbol}] ✓ State updated → {self.state.value}, net={self.net_quantity}, entry={self.entry_price}")
        
        log_calculation(logger, "State update summary", 
                      {"old_state": old_state.value, "new_state": self.state.value, 
                       "old_entry": old_entry_price, "new_entry": self.entry_price}, 
                      f"State: {self.state.value}, Net: {self.net_quantity}, Entry: {self.entry_price}")

    def record_pending_order(self, order_id: str, timestamp: float = None):
        """Record the ID of a newly placed, pending order."""
        self.pending_order_id = order_id
        self.pending_order_ts = timestamp
        logger.info(f"[{self.symbol}] Recorded pending order: {order_id}")

    def clear_pending_order(self):
        """Clear the pending order ID after it's resolved (filled or failed)."""
        self.pending_order_id = None
        self.pending_order_ts = None
        logger.info(f"[{self.symbol}] Cleared pending order.")


    def record_signal(self, signal: Signal):
        if signal in ('BUY', 'SELL'):
            self.last_signal = signal

    # -------- Guard Rails --------
    def validate_within_limits(self, proposed_signed_qty: int) -> bool:
        """Ensure proposed order keeps net within max shares and respects grid policy."""
        if proposed_signed_qty == 0:
            return False
        projected = self.net_quantity + proposed_signed_qty
        return abs(projected) <= self.max_shares
