"""
Main entry point for multi-symbol trading bot.
Manages concurrent trading for multiple symbols with individual strategies and state management.
Enhanced with comprehensive execution logging for debugging and monitoring.
"""

import time
from datetime import datetime, timedelta
import logging
from typing import Optional, Dict
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from logging_config import setup_logging, get_symbol_logger
from logging_config import (log_function_call, log_calculation, log_state_change, 
                            log_decision, log_execution_step)
import config
from alpaca_connector import AlpacaConnector
from contract_selector import ContractSelector
from strategy import Strategy
from order_manager import OrderManager
from state_manager import StateManager
from pnl_tracker import PnlTracker
from scheduler import Scheduler


# Main logger for orchestration
main_logger = setup_logging('MAIN')


class SymbolTrader:
    """Manages trading for a single symbol."""
    
    def __init__(self, symbol: str, alpaca, scheduler: Scheduler):
        self.symbol = symbol
        self.alpaca = alpaca
        self.scheduler = scheduler
        self.logger = get_symbol_logger(symbol)
        
        # Initialize components for this symbol
        self.strategy = Strategy(symbol=symbol)
        self.state_manager = StateManager(symbol=symbol)
        self.pnl_tracker = PnlTracker(symbol=symbol)
        self.order_manager = OrderManager(alpaca)
        
        self.initialized = False
        self.running = True
        self.current_position = 0  # Net position

    def _fetch_initial_bars(self) -> None:
        """Fetch at least MIN_BARS 1-minute bars and seed the strategy."""
        self.logger.info(f"[{self.symbol}] Initializing strategy with bars...")
        bars = []
        try:
            self.logger.debug(f"[{self.symbol}] Requesting historical bars from Alpaca...")
            start_dt = (datetime.now() - timedelta(days=5)).strftime('%Y-%m-%d')
            raw_bars = self.alpaca.get_bars(self.symbol, config.BAR_SIZE, start=start_dt)
            if len(raw_bars) > config.MIN_BARS:
                raw_bars = raw_bars[-config.MIN_BARS:]
            for bar in raw_bars:
                class Bar: pass
                b = Bar()
                b.date, b.open, b.high, b.low, b.close, b.volume = bar.t, bar.o, bar.h, bar.l, bar.c, bar.v
                bars.append(b)
            self.logger.info(f"[{self.symbol}] Received {len(bars)} historical bars from Alpaca")
        except Exception as e:
            self.logger.error(f"[{self.symbol}] Historical data request failed: {e}")
            raise RuntimeError(f"Failed to fetch historical bars for {self.symbol}: {e}") from e
        
        if len(bars) < config.MIN_BARS:
            raise RuntimeError(f"Insufficient bars received for {self.symbol}: {len(bars)} < {config.MIN_BARS}")
        
        seed = bars[-config.MIN_BARS:]
        for b in seed:
            self.strategy.add_bar(b)
        self.strategy.calculate_emas()
        self.logger.info(f"[{self.symbol}] Seeded strategy with {len(seed)} bars")

    def _sync_state_from_account(self):
        """Reconcile FSM with live account positions."""
        try:
            log_execution_step(self.logger, "State Sync", "Syncing bot state with broker account", 
                             {"symbol": self.symbol})
            
            net = 0
            entry = None
            for pos in self.alpaca.list_positions():
                if pos.symbol == self.symbol:
                    net = int(float(pos.qty))
                    entry = float(pos.avg_entry_price) if pos.avg_entry_price else None
                    log_calculation(self.logger, "Account position found", 
                                  {"symbol": self.symbol, "qty": net}, 
                                  f"Entry: ${entry:.2f}" if entry else "No entry")
                    break
            
            old_net = self.state_manager.net_quantity
            old_entry = self.state_manager.entry_price
            
            self.state_manager.net_quantity = net
            self.state_manager.entry_price = entry if net != 0 else None
            
            log_state_change(self.logger, f"Position[{self.symbol}]", 
                           f"net={old_net}, entry={old_entry}", 
                           f"net={net}, entry={entry}", 
                           "Synced from broker account")
            
            # Sync PnL tracker with account state
            self.pnl_tracker.position.net_quantity = net
            self.pnl_tracker.position.entry_price = entry
            
            from state_manager import BotState
            max_shares = self.state_manager.max_shares
            old_state = self.state_manager.state
            
            if net == 0: 
                self.state_manager.state = BotState.FLAT
            elif net == max_shares: 
                self.state_manager.state = BotState.LONG_1
            elif net == -max_shares: 
                self.state_manager.state = BotState.SHORT_1
            elif net > 0:
                self.state_manager.state = BotState.LONG_1
                self.logger.warning(f"[{self.symbol}] Partial long position {net}, expected {max_shares}")
            elif net < 0:
                self.state_manager.state = BotState.SHORT_1
                self.logger.warning(f"[{self.symbol}] Partial short position {net}, expected {-max_shares}")
            
            log_state_change(self.logger, f"FSM State[{self.symbol}]", 
                           old_state.value if old_state else "UNKNOWN", 
                           self.state_manager.state.value, 
                           f"State set based on position (net={net})")
            
            self.logger.info(f"[{self.symbol}] ✓ Synced state → {self.state_manager.state}, net={net}, entry={entry}")
            
            # Also sync the strategy's entry tracking
            if net != 0 and entry is not None:
                side = 'LONG' if net > 0 else 'SHORT'
                self.strategy.set_entry(entry, side)
                log_execution_step(self.logger, "Strategy Entry Sync", "Set strategy entry tracking", 
                                 {"side": side, "entry": entry})
            else:
                self.strategy.clear_entry()
                log_execution_step(self.logger, "Strategy Entry Sync", "Cleared strategy entry tracking", 
                                 {"reason": "No position or no entry price"})

        except Exception as e:
            self.logger.warning(f"[{self.symbol}] State sync warning: {e}")

    def _fetch_latest_bar(self):
        """Fetch the most recent 1-minute bar."""
        try:
            self.logger.debug(f"[{self.symbol}] Requesting latest bar from Alpaca...")
            bar = self.alpaca.get_latest_bar(self.symbol)
            if bar:
                # Check for staleness
                now = datetime.now(bar.t.tzinfo)
                age = (now - bar.t).total_seconds()
                if age > 300:  # 5 minutes
                    self.logger.warning(f"[{self.symbol}] Stale data detected! Bar time: {bar.t}, Current: {now}, Age: {age:.0f}s. Ignoring.")
                    return None

                class Bar: pass
                b = Bar()
                b.date, b.open, b.high, b.low, b.close, b.volume = bar.t, bar.o, bar.h, bar.l, bar.c, bar.v
                print(f"[{self.symbol}] Updated bar data: {b.date}, O: {b.open}, Close: {b.close}, High: {b.high}, Low: {b.low}, Volume: {b.volume}, ")
                return b
            return None
        except Exception as e:
            self.logger.debug(f"[{self.symbol}] Latest bar request failed: {e}")
            return None

    def initialize(self):
        """Initialize this symbol trader."""
        try:
            self._fetch_initial_bars()
            self._sync_state_from_account()
            self.initialized = True
            self.logger.info(f"[{self.symbol}] ✓ Initialized successfully")
            return True
        except Exception as e:
            self.logger.error(f"[{self.symbol}] ✗ Initialization failed: {e}")
            return False

    def _check_pending_order(self) -> Optional[dict]:
        """Check status of an in-flight order."""
        if not self.state_manager.pending_order_id:
            return None

        self.logger.info(f"[{self.symbol}] Checking pending order {self.state_manager.pending_order_id}")
        try:
            order = self.alpaca.get_order(self.state_manager.pending_order_id)
            
            if order.status == 'filled':
                self.logger.info(f"[{self.symbol}] Pending order FILLED.")
                avg_price = float(order.filled_avg_price)
                filled_qty = int(float(order.filled_qty))
                signed_qty = filled_qty if order.side == 'buy' else -filled_qty
                
                # Capture pre-fill state to detect position changes
                old_net_qty = self.state_manager.net_quantity

                self.state_manager.update_state_after_fill(avg_price, signed_qty)
                self.pnl_tracker.apply_fill(avg_price, signed_qty)

                # Set entry in strategy if a new position was opened
                if old_net_qty == 0 and self.state_manager.net_quantity != 0:
                    side = 'LONG' if signed_qty > 0 else 'SHORT'
                    self.strategy.set_entry(avg_price, side)
                
                self.state_manager.clear_pending_order()
                return {'symbol': self.symbol, 'status': 'success', 'trade': f"FILL {signed_qty} @ {avg_price}"}
            
            elif order.status in ['canceled', 'expired', 'rejected']:
                self.logger.warning(f"[{self.symbol}] Order {order.id} failed or was canceled ({order.status}).")
                self.state_manager.clear_pending_order()
                return {'symbol': self.symbol, 'status': 'failed_order', 'trade': 'FAIL'}

            # Check for timeout
            elif self.state_manager.pending_order_ts and (time.time() - self.state_manager.pending_order_ts > config.TIMEOUT_MARKET):
                self.logger.warning(f"[{self.symbol}] Order {order.id} timed out ({time.time() - self.state_manager.pending_order_ts:.1f}s). Escalating to MARKET...")
                try:
                    qty = int(float(order.qty))
                    filled = int(float(order.filled_qty))
                    remaining = qty - filled
                    
                    if remaining > 0:
                        # Cancel existing limit order
                        self.alpaca.cancel_order(order.id)
                        
                        # Determine direction
                        side = order.side  # 'buy' or 'sell'
                        signed_qty = remaining if side == 'buy' else -remaining
                        
                        # Place market order immediately
                        task = self.order_manager.place_market_order(side, signed_qty, self.symbol)
                        if task and task.trade:
                            self.logger.info(f"[{self.symbol}] Escalated to MARKET order {task.trade.id}")
                            # Update tracking to the new order
                            self.state_manager.record_pending_order(task.trade.id, time.time())
                            return {'symbol': self.symbol, 'status': 'escalated', 'trade': f"MARKET {remaining}"}
                        else:
                            self.logger.error(f"[{self.symbol}] Failed to place escalation market order.")
                            self.state_manager.clear_pending_order()
                    else:
                        self.state_manager.clear_pending_order()
                        
                except Exception as e:
                    self.logger.error(f"[{self.symbol}] Failed to escalate timed-out order: {e}")
                    # Fallback: try to cancel and clear
                    try: self.alpaca.cancel_order(order.id)
                    except: pass
                    self.state_manager.clear_pending_order()

        except Exception as e:
            self.logger.error(f"[{self.symbol}] Error checking pending order: {e}")
            self.state_manager.clear_pending_order() # Clear to avoid getting stuck
        
        return {'symbol': self.symbol, 'status': 'pending_order', 'trade': 'PENDING'}

    def _process_signals(self) -> dict:
        """Generate signals and place new orders if applicable."""
        log_execution_step(self.logger, "Signal Processing", "Starting signal generation and order placement", 
                         {"symbol": self.symbol, "cycle": "signal_process"})
        
        # 1) Data update
        latest_bar = self._fetch_latest_bar()
        if latest_bar and (self.strategy.get_bar_count() == 0 or latest_bar.date != self.strategy.bars.iloc[-1]['date']):
            self.strategy.add_bar(latest_bar)
            self.strategy.calculate_emas()
            log_calculation(self.logger, "Bar data update", 
                          {"bar_date": latest_bar.date, "close": latest_bar.close}, 
                          f"Total bars: {self.strategy.get_bar_count()}")
            self.logger.debug(f"[{self.symbol}] Updated bar data: {latest_bar.date} Close: {latest_bar.close}")

        # 2) Signal generation
        signal = self.strategy.get_signal()
        #if signal != 'HOLD': 
        self.logger.info(f"[{self.symbol}] 🎯 Signal generated: {signal}")
        log_calculation(self.logger, "Signal generation result", 
                      {"strategy_state": self.state_manager.state.value}, 
                      signal)

        # 3) Log current state
        current_emas = self.strategy.get_current_emas()
        current_state = self.state_manager.get_snapshot()
        self.logger.info(f"[{self.symbol}] STATE: {current_state.state} | Net Qty: {current_state.quantity}")
        self.logger.info(f"[{self.symbol}] EMA: Current ={current_emas.get('current', 0):.4f} Fast={current_emas.get('fast', 0):.4f}, Med={current_emas.get('medium', 0):.4f}, Slow={current_emas.get('slow', 0):.4f}")
        
        log_execution_step(self.logger, "State Summary", "Current bot state", 
                         {"state": current_state.state, "qty": current_state.quantity, 
                          "entry": current_state.entry_price, "signal": signal})
        
        # 4) Order execution
        trade_summary = "HOLD"
        can_trade = self.state_manager.can_trade(signal)
        allow_new = self.scheduler.allow_new_positions()
        
        log_decision(self.logger, "Trade Execution", "Can execute trade", can_trade, 
                   {"state_allows": can_trade, "scheduler_allows": allow_new})
        
        if can_trade and allow_new:
            signed_qty = self.state_manager.get_next_order_quantity(signal)
            if signed_qty != 0:
                action = 'BUY' if signed_qty > 0 else 'SELL'
                log_execution_step(self.logger, "Order Placement", "Placing order based on signal", 
                                 {"action": action, "qty": abs(signed_qty), "signal": signal})
                
                task = self.order_manager.place_order(action, signed_qty, self.symbol)
                if task and task.trade:
                    self.state_manager.record_pending_order(task.trade.id, time.time())
                    trade_summary = f"PLACE {action} {abs(signed_qty)}"
                    log_calculation(self.logger, "Order placement outcome", 
                                  {"order_id": task.trade.id, "action": action, "qty": abs(signed_qty)}, 
                                  "SUCCESS")
                else:
                    trade_summary = "FAIL_TO_PLACE"
                    log_decision(self.logger, "Order Placement", "Order placed successfully", False, 
                               {"action": action, "qty": signed_qty})
        elif signal != 'HOLD':
            # Log why we didn't trade despite a signal
            reason = []
            if not can_trade: reason.append(f"StateManager rejected (State: {self.state_manager.state})")
            if not allow_new: reason.append("Scheduler blocked")
            self.logger.info(f"[{self.symbol}] ⚠️ Signal {signal} ignored: {', '.join(reason)}")
            log_decision(self.logger, "Trade Execution", "Signal executed", False, 
                       {"reasons": reason})
        
        return {'symbol': self.symbol, 'status': 'success', 'signal': signal, 'trade': trade_summary}

    def run_cycle(self, iteration: int) -> dict:
        """Run one trading cycle for this symbol."""
        if not self.initialized:
            return {'symbol': self.symbol, 'status': 'not_initialized'}
        
        try:
            log_execution_step(self.logger, "Cycle Start", f"Starting trading cycle #{iteration}", 
                             {"symbol": self.symbol, "iteration": iteration})
            
            # Priority 1: Check if we have an order in-flight
            result = self._check_pending_order()
            if result:
                log_execution_step(self.logger, "Cycle Result", "Cycle completed (pending order check)", 
                                 {"symbol": self.symbol, "result_status": result.get('status')})
                return result

            # Priority 2: If no pending order, process signals for a new trade
            result = self._process_signals()

            # Always update PnL at the end of the cycle
            try:
                mark_price = self.order_manager._get_bid_ask_mid(self.symbol)[2]
                if not mark_price and self.strategy.get_bar_count() > 0:
                    mark_price = float(self.strategy.bars.iloc[-1]['close'])
                
                if mark_price:
                    self.pnl_tracker.update_unrealized(mark_price)
                    s = self.pnl_tracker.summary()
                    self.logger.info(f"[{self.symbol}] 💰 PnL: realized=${s['realized']:.2f} unrealized=${s['unrealized']:.2f} total=${s['total']:.2f}")
                    
                    log_calculation(self.logger, "PnL Update", 
                                  {"mark_price": mark_price, "position": self.pnl_tracker.position.net_quantity}, 
                                  f"Total: ${s['total']:.2f}")
                    result['pnl'] = s
            except Exception as e:
                self.logger.warning(f"[{self.symbol}] PnL update warning: {e}")
            
            log_execution_step(self.logger, "Cycle Complete", f"Trading cycle #{iteration} finished", 
                             {"symbol": self.symbol, "status": result.get('status'), 
                              "signal": result.get('signal'), "trade": result.get('trade')})
            
            return result
            
        except Exception as e:
            self.logger.error(f"[{self.symbol}] ❌ Error in trading cycle: {e}")
            return {'symbol': self.symbol, 'status': 'error', 'error': str(e)}


class MultiSymbolBot:
    """Main bot orchestrator for multi-symbol trading."""
    
    def __init__(self):
        self.connector = AlpacaConnector()
        self.scheduler = Scheduler()
        self.symbol_traders: Dict[str, SymbolTrader] = {}
        self.valid_symbols = []
        
    def initialize(self) -> bool:
        """Initialize the bot and all symbol traders."""
        main_logger.info("🚀 Initializing Multi-Symbol Trading Bot")
        
        # 1) Connect to Alpaca
        if not self.connector.connect():
            main_logger.error("Initial connect failed; aborting")
            return False
        
        # Inject API into Scheduler
        self.scheduler.set_api(self.connector.alpaca)
        
        # 2) Validate symbols
        alpaca = self.connector.alpaca
        selector = ContractSelector(alpaca)
        try:
            self.valid_symbols = selector.validate_all_symbols()
            main_logger.info(f"✓ Validated {len(self.valid_symbols)} symbols: {', '.join(self.valid_symbols)}")
        except Exception as e:
            main_logger.error(f"Symbol validation failed: {e}")
            return False
        
        # 3) Initialize symbol traders
        for symbol in self.valid_symbols:
            trader = SymbolTrader(symbol, alpaca, self.scheduler)
            if trader.initialize():
                self.symbol_traders[symbol] = trader
            else:
                main_logger.warning(f"Failed to initialize trader for {symbol}, skipping")
        
        if not self.symbol_traders:
            main_logger.error("No symbol traders initialized successfully")
            return False
        
        main_logger.info(f"✓ Initialized {len(self.symbol_traders)} symbol traders")
        return True
    
    def run(self) -> int:
        """Main trading loop."""
        if not self.initialize():
            return 1
        
        main_logger.info("Starting main trading loop (30s0-second cycles)")
        
        try:
            iteration = 0
            market_closed_logged = False
            while True:
                # 1) Check connection
                if not self.connector.is_connected():
                    main_logger.warning("Connection lost, attempting reconnect...")
                    if not self.connector.reconnect():
                        main_logger.error("Reconnection failed. Exiting.")
                        return 2
                    main_logger.info("Reconnection successful")
                
                # 2) Check market hours
                if not self.scheduler.is_market_open():
                    if not market_closed_logged:
                        next_open = self.scheduler.get_next_market_open()
                        main_logger.info(f"Market closed till {next_open}")
                        market_closed_logged = True
                    time.sleep(config.LOOP_INTERVAL)
                    continue
                
                market_closed_logged = False
                
                iteration += 1
                loop_start = time.time()
                main_logger.info(f"\n{'='*80}\nCYCLE #{iteration} START - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n{'='*80}")
                
                # 3) Run all symbol traders in parallel
                results = []
                with ThreadPoolExecutor(max_workers=len(self.symbol_traders)) as executor:
                    futures = {
                        executor.submit(trader.run_cycle, iteration): symbol 
                        for symbol, trader in self.symbol_traders.items()
                    }
                    
                    for future in as_completed(futures):
                        symbol = futures[future]
                        try:
                            result = future.result()
                            results.append(result)
                        except Exception as e:
                            main_logger.error(f"Error in {symbol} trader: {e}")
                            results.append({'symbol': symbol, 'status': 'exception', 'error': str(e)})
                
                # 4) Summary
                total_pnl = sum(r.get('pnl', {}).get('total', 0) for r in results if 'pnl' in r)
                active_trades = sum(1 for r in results if r.get('trade', 'HOLD') != 'HOLD')
                
                main_logger.info(f"\n{'='*80}")
                main_logger.info(f"CYCLE #{iteration} COMPLETE - Active Trades: {active_trades} - Total PnL: ${total_pnl:.2f}")
                main_logger.info(f"{'='*80}")
                
                # 5) Sleep until next cycle
                elapsed = time.time() - loop_start
                sleep_time = max(0, config.LOOP_INTERVAL - elapsed)
                main_logger.debug(f"Sleeping {sleep_time:.2f}s until next cycle")
                time.sleep(sleep_time)
                
        except KeyboardInterrupt:
            main_logger.info("KeyboardInterrupt received. Shutting down...")
            try:
                self.connector.disconnect()
            except Exception:
                pass
            return 0
        except Exception as e:
            main_logger.exception(f"Fatal error in main loop: {e}")
            try:
                self.connector.disconnect()
            except Exception:
                pass
            return 3


if __name__ == '__main__':
    bot = MultiSymbolBot()
    exit_code = bot.run()
    raise SystemExit(exit_code)
