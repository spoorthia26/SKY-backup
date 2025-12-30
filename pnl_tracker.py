"""
Session PnL tracking for the trading bot.
Tracks realized and unrealized PnL with session reset at startup.
Includes advanced metrics: win rate, Sharpe ratio, max drawdown.
"""

import logging
from dataclasses import dataclass
from typing import Optional, List
from datetime import datetime
import numpy as np

import config

logger = logging.getLogger(__name__)


@dataclass
class PositionPnl:
    net_quantity: int = 0  # +long, -short
    entry_price: Optional[float] = None


@dataclass
class TradeRecord:
    """Record of a completed trade."""
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    quantity: int
    pnl: float
    side: str  # 'LONG' or 'SHORT'


class PnlTracker:
    """Tracks session PnL for current and closed trades with advanced analytics."""

    def __init__(self, symbol: str = 'UNKNOWN'):
        self.symbol = symbol
        self.session_realized: float = 0.0
        self.unrealized: float = 0.0
        self.multiplier: float = 1.0  # No multiplier for stocks
        self.position = PositionPnl()
        
        # Advanced tracking
        self.trade_history: List[TradeRecord] = []
        self.pnl_history: List[float] = []  # For Sharpe ratio calculation
        self.peak_equity: float = 0.0
        self.max_drawdown: float = 0.0
        self.winning_trades: int = 0
        self.losing_trades: int = 0
        self.total_trades: int = 0
        
        logger.info(f"[{self.symbol}] PnL Tracker initialized")

    def reset_session(self):
        """Reset session PnL and metrics."""
        self.session_realized = 0.0
        self.unrealized = 0.0
        self.position = PositionPnl()
        self.trade_history.clear()
        self.pnl_history.clear()
        self.peak_equity = 0.0
        self.max_drawdown = 0.0
        self.winning_trades = 0
        self.losing_trades = 0
        self.total_trades = 0
        logger.info(f"[{self.symbol}] PnL session reset")

    def apply_fill(self, avg_fill_price: float, signed_qty: int):
        """Apply a trade fill to update realized and position state."""
        if signed_qty == 0:
            return

        new_net = self.position.net_quantity + signed_qty

        # Closing or reducing existing exposure generates realized PnL for the reduced portion
        if self.position.net_quantity != 0 and (self.position.net_quantity > 0 > signed_qty or self.position.net_quantity < 0 < signed_qty):
            # Determine reduced quantity (can't realize more than existing exposure)
            reduced_qty = min(abs(self.position.net_quantity), abs(signed_qty))
            direction = 1 if self.position.net_quantity > 0 else -1  # +1 long, -1 short

            if self.position.entry_price is not None:
                if direction > 0:
                    # Closing long -> (sell_price - entry) * qty * multiplier
                    realized = (avg_fill_price - self.position.entry_price) * reduced_qty * self.multiplier
                else:
                    # Closing short -> (entry - buy_price) * qty * multiplier
                    realized = (self.position.entry_price - avg_fill_price) * reduced_qty * self.multiplier
                
                self.session_realized += realized
                self.pnl_history.append(realized)
                
                # Track winning/losing trades
                self.total_trades += 1
                if realized > 0:
                    self.winning_trades += 1
                else:
                    self.losing_trades += 1
                
                # Record trade
                side = 'LONG' if direction > 0 else 'SHORT'
                trade_record = TradeRecord(
                    entry_time=datetime.now(),  # Simplified - could track actual entry time
                    exit_time=datetime.now(),
                    entry_price=self.position.entry_price,
                    exit_price=avg_fill_price,
                    quantity=reduced_qty,
                    pnl=realized,
                    side=side
                )
                self.trade_history.append(trade_record)
                
                logger.info(f"[{self.symbol}] Realized PnL: {realized:.2f}, session_realized={self.session_realized:.2f}")

        # Update entry price for net after fill
        if self.position.net_quantity == 0:
            # Opening new net position
            self.position.entry_price = avg_fill_price
        elif (self.position.net_quantity > 0 and signed_qty > 0) or (self.position.net_quantity < 0 and signed_qty < 0):
            # Adding to same direction -> weighted average
            total_qty = abs(self.position.net_quantity) + abs(signed_qty)
            if total_qty != 0:
                weight_existing = abs(self.position.net_quantity) / total_qty
                weight_new = abs(signed_qty) / total_qty
                self.position.entry_price = (self.position.entry_price or avg_fill_price) * weight_existing + avg_fill_price * weight_new
        else:
            # Reducing/reversing; if crossing through zero, entry for new side = avg_fill_price
            if new_net == 0:
                self.position.entry_price = None
            else:
                self.position.entry_price = avg_fill_price

        self.position.net_quantity = new_net
        logger.info(f"[{self.symbol}] Position updated -> net={self.position.net_quantity}, entry={self.position.entry_price}")
        
        # Update max drawdown
        self._update_drawdown()

    def update_unrealized(self, mark_price: Optional[float]):
        """Update unrealized PnL based on current market price."""
        if mark_price is None or self.position.entry_price is None or self.position.net_quantity == 0:
            self.unrealized = 0.0
            return
        qty = abs(self.position.net_quantity)
        if self.position.net_quantity > 0:
            self.unrealized = (mark_price - self.position.entry_price) * qty
        else:
            self.unrealized = (self.position.entry_price - mark_price) * qty
        
        # Update max drawdown
        self._update_drawdown()
    
    def _update_drawdown(self):
        """Update maximum drawdown tracking."""
        total_equity = self.session_realized + self.unrealized
        if total_equity > self.peak_equity:
            self.peak_equity = total_equity
        
        if self.peak_equity > 0:
            current_drawdown = (self.peak_equity - total_equity) / self.peak_equity
            if current_drawdown > self.max_drawdown:
                self.max_drawdown = current_drawdown

    def get_win_rate(self) -> float:
        """Calculate win rate percentage."""
        if self.total_trades == 0:
            return 0.0
        return (self.winning_trades / self.total_trades) * 100
    
    def get_profit_factor(self) -> float:
        """Calculate profit factor (gross profit / gross loss)."""
        if not self.trade_history:
            return 0.0
        
        gross_profit = sum(t.pnl for t in self.trade_history if t.pnl > 0)
        gross_loss = abs(sum(t.pnl for t in self.trade_history if t.pnl < 0))
        
        if gross_loss == 0:
            return float('inf') if gross_profit > 0 else 0.0
        
        return gross_profit / gross_loss
    
    def get_sharpe_ratio(self, risk_free_rate: float = 0.0) -> float:
        """
        Calculate Sharpe ratio (annualized).
        
        Args:
            risk_free_rate: Annual risk-free rate (default 0%)
        
        Returns:
            float: Sharpe ratio
        """
        if len(self.pnl_history) < 2:
            return 0.0
        
        returns = np.array(self.pnl_history)
        mean_return = np.mean(returns)
        std_return = np.std(returns)
        
        if std_return == 0:
            return 0.0
        
        # Annualize assuming ~252 trading days, ~390 minutes per day
        # Each trade is approximately every 60 seconds
        periods_per_year = 252 * 6.5 * 60  # trading days * hours * minutes
        
        sharpe = (mean_return - risk_free_rate) / std_return * np.sqrt(periods_per_year)
        return sharpe
    
    def get_average_win(self) -> float:
        """Get average winning trade amount."""
        winning = [t.pnl for t in self.trade_history if t.pnl > 0]
        return np.mean(winning) if winning else 0.0
    
    def get_average_loss(self) -> float:
        """Get average losing trade amount."""
        losing = [t.pnl for t in self.trade_history if t.pnl < 0]
        return np.mean(losing) if losing else 0.0

    def summary(self) -> dict:
        """Get comprehensive PnL summary with advanced metrics."""
        return {
            'realized': round(self.session_realized, 2),
            'unrealized': round(self.unrealized, 2),
            'total': round(self.session_realized + self.unrealized, 2),
            'net_quantity': self.position.net_quantity,
            'entry_price': self.position.entry_price,
            'multiplier': self.multiplier,
            # Advanced metrics
            'total_trades': self.total_trades,
            'winning_trades': self.winning_trades,
            'losing_trades': self.losing_trades,
            'win_rate': round(self.get_win_rate(), 2),
            'profit_factor': round(self.get_profit_factor(), 2),
            'sharpe_ratio': round(self.get_sharpe_ratio(), 2),
            'max_drawdown': round(self.max_drawdown * 100, 2),  # as percentage
            'avg_win': round(self.get_average_win(), 2),
            'avg_loss': round(self.get_average_loss(), 2),
        }
    
    def detailed_report(self) -> str:
        """Generate a detailed text report of PnL and metrics."""
        s = self.summary()
        report = f"""
╔═══════════════════════════════════════════════════════════════╗
║ PnL REPORT - {self.symbol:^48} ║
╠═══════════════════════════════════════════════════════════════╣
║ PROFIT & LOSS                                                  ║
║   Realized PnL:        ${s['realized']:>12.2f}                    ║
║   Unrealized PnL:      ${s['unrealized']:>12.2f}                    ║
║   Total PnL:           ${s['total']:>12.2f}                    ║
╠═══════════════════════════════════════════════════════════════╣
║ TRADING STATISTICS                                             ║
║   Total Trades:        {s['total_trades']:>12}                    ║
║   Winning Trades:      {s['winning_trades']:>12}                    ║
║   Losing Trades:       {s['losing_trades']:>12}                    ║
║   Win Rate:            {s['win_rate']:>11.2f}%                    ║
╠═══════════════════════════════════════════════════════════════╣
║ PERFORMANCE METRICS                                            ║
║   Profit Factor:       {s['profit_factor']:>12.2f}                    ║
║   Sharpe Ratio:        {s['sharpe_ratio']:>12.2f}                    ║
║   Max Drawdown:        {s['max_drawdown']:>11.2f}%                    ║
║   Avg Win:             ${s['avg_win']:>12.2f}                    ║
║   Avg Loss:            ${s['avg_loss']:>12.2f}                    ║
╠═══════════════════════════════════════════════════════════════╣
║ CURRENT POSITION                                               ║
║   Net Quantity:        {s['net_quantity']:>12}                    ║
║   Entry Price:         ${s['entry_price'] if s['entry_price'] else 0:>12.2f}                    ║
╚═══════════════════════════════════════════════════════════════╝
"""
        return report


