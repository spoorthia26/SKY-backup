"""
Logging configuration for the trading bot with clean, readable formatting.
Supports per-symbol logging for multi-symbol trading.
Enhanced with function execution tracking, parameter/return value logging, and state change monitoring.
"""

import logging
import os
import functools
import traceback
import inspect
from datetime import datetime
from typing import Any, Callable, Optional


class CleanBotFormatter(logging.Formatter):
    """Custom formatter for clean, readable bot logs."""
    
    def __init__(self):
        super().__init__()
        
    def format(self, record):
        # Get clean timestamp (just time, not full date)
        timestamp = datetime.fromtimestamp(record.created).strftime('%H:%M:%S')
        
        # Clean up logger names with emojis for visual clarity
        name = record.name
        if name == 'logging_config':
            name = '🤖 BOT'
        elif name == 'ib_connector' or name == 'alpaca_connector':
            name = '🔌 CONN'
        elif name == 'contract_selector':
            name = '📋 CONTRACT'
        elif name == 'strategy':
            name = '📊 STRATEGY'
        elif name == 'state_manager':
            name = '⚡ STATE'
        elif name == 'order_manager':
            name = '📈 ORDER'
        elif name == 'scheduler':
            name = '⏰ SCHEDULE'
        elif name == 'pnl_tracker':
            name = '💰 PNL'
        elif name.startswith('ib_insync'):
            # Skip most IB API debug messages
            if record.levelno <= logging.DEBUG:
                return ""  # Return empty string to skip
            name = '🌐 IB_API'
        else:
            name = f'📝 {name.upper()}'
            
        # Level indicators
        if record.levelno >= logging.ERROR:
            level = '❌ ERROR'
        elif record.levelno >= logging.WARNING:
            level = '⚠️  WARN '
        elif record.levelno >= logging.INFO:
            level = 'ℹ️  INFO '
        else:
            level = '🔍 DEBUG'
            
        # Format message with clear structure
        message = record.getMessage()
        
        # Special formatting for key bot events
        if "CYCLE START" in message:
            return f"\n{timestamp} 🔄 ═══ {message} ═══"
        elif "SIGNAL:" in message:
            return f"{timestamp} 🎯 {name:15} | {message}"
        elif "EMA" in message and ":" in message:
            return f"{timestamp} 📈 {name:15} | {message}"
        elif "STATE:" in message:
            return f"{timestamp} ⚡ {name:15} | {message}"
        else:
            return f"{timestamp} {level} {name:15} | {message}"


# Global variable to hold the shared file handler
_SHARED_FILE_HANDLER = None

def setup_logging(symbol: str = 'MAIN'):
    """
    Set up clean, readable logging configuration for the bot.
    
    Args:
        symbol: Symbol name for logger identification (default 'MAIN' for main process)
    
    Returns:
        logger: Configured logger instance
    """
    global _SHARED_FILE_HANDLER
    
    # Create logs directory if it doesn't exist
    log_dir = 'logs'
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    
    # Initialize shared file handler if it doesn't exist
    if _SHARED_FILE_HANDLER is None:
        # Create log filename with timestamp (generic name for combined logs)
        timestamp = datetime.now().strftime('%Y%m%d')
        log_file = os.path.join(log_dir, f'bot_log_{timestamp}.log')
        
        # Create custom formatter
        formatter = CleanBotFormatter()
        
        # File handler (keeps all messages including debug)
        _SHARED_FILE_HANDLER = logging.FileHandler(log_file, encoding='utf-8')
        _SHARED_FILE_HANDLER.setFormatter(formatter)
        _SHARED_FILE_HANDLER.setLevel(logging.DEBUG)
        
        print(f"🚀 Trading Bot Logging Started - File: {log_file}")
    
    # Create logger for this symbol
    logger_name = f'bot.{symbol}' if symbol != 'MAIN' else 'bot'
    logger = logging.getLogger(logger_name)
    
    # Clear any existing handlers for this logger
    logger.handlers.clear()
    logger.propagate = False
    
    # Create custom formatter for console
    formatter = CleanBotFormatter()
    
    # Console handler (info level for cleaner output)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)
    
    # Configure logger
    logger.setLevel(logging.DEBUG)
    logger.addHandler(_SHARED_FILE_HANDLER)
    logger.addHandler(console_handler)
    
    # Reduce noise from external libraries
    logging.getLogger('ib_insync.client').setLevel(logging.WARNING)
    logging.getLogger('ib_insync.wrapper').setLevel(logging.WARNING) 
    logging.getLogger('ib_insync.ib').setLevel(logging.INFO)
    logging.getLogger('ib_insync.contract').setLevel(logging.WARNING)
    
    return logger


def get_symbol_logger(symbol: str):
    """
    Get or create a logger for a specific symbol.
    
    Args:
        symbol: Symbol name for the logger
    
    Returns:
        logger: Logger instance for the symbol
    """
    logger_name = f'bot.{symbol}'
    logger = logging.getLogger(logger_name)
    
    # If logger doesn't have handlers, set it up
    if not logger.handlers:
        return setup_logging(symbol)
    
    return logger


# ============================================================================
# Enhanced Logging Utilities for Function Execution Tracking
# ============================================================================

def _format_value(value: Any, max_length: int = 100) -> str:
    """Format a value for logging, truncating if too long."""
    try:
        if isinstance(value, (list, tuple)) and len(value) > 5:
            formatted = f"{type(value).__name__}(len={len(value)}, sample={list(value[:3])}...)"
        elif isinstance(value, dict) and len(value) > 5:
            sample_keys = list(value.keys())[:3]
            formatted = f"dict(len={len(value)}, keys={sample_keys}...)"
        else:
            formatted = str(value)
        
        if len(formatted) > max_length:
            return formatted[:max_length] + "..."
        return formatted
    except Exception:
        return f"<{type(value).__name__}>"


def log_function_call(logger: Optional[logging.Logger] = None, 
                     log_params: bool = True, 
                     log_return: bool = True,
                     log_level: int = logging.DEBUG):
    """
    Decorator to log function calls with parameters and return values.
    
    Args:
        logger: Logger instance to use (if None, will use function's module logger)
        log_params: Whether to log input parameters
        log_return: Whether to log return value
        log_level: Logging level to use (default: DEBUG)
    
    Usage:
        @log_function_call(log_params=True, log_return=True)
        def my_function(param1, param2):
            return result
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            # Get logger
            func_logger = logger or logging.getLogger(func.__module__)
            
            # Get function info
            func_name = func.__qualname__
            
            # Log function entry with parameters
            if log_params:
                try:
                    # Get parameter names and values
                    sig = inspect.signature(func)
                    bound_args = sig.bind(*args, **kwargs)
                    bound_args.apply_defaults()
                    
                    # Format parameters
                    param_strs = []
                    for param_name, param_value in bound_args.arguments.items():
                        if param_name == 'self':
                            # For instance methods, include class info
                            param_strs.append(f"self=<{param_value.__class__.__name__}>")
                        else:
                            param_strs.append(f"{param_name}={_format_value(param_value)}")
                    
                    param_str = ", ".join(param_strs) if param_strs else "(no params)"
                    func_logger.log(log_level, f"→ CALL: {func_name}({param_str})")
                except Exception as e:
                    func_logger.log(log_level, f"→ CALL: {func_name}() [param logging error: {e}]")
            else:
                func_logger.log(log_level, f"→ CALL: {func_name}()")
            
            # Execute function
            try:
                result = func(*args, **kwargs)
                
                # Log function exit with return value
                if log_return:
                    func_logger.log(log_level, f"← RETURN: {func_name}() = {_format_value(result)}")
                else:
                    func_logger.log(log_level, f"← RETURN: {func_name}()")
                
                return result
            
            except Exception as e:
                func_logger.error(f"✗ EXCEPTION in {func_name}(): {type(e).__name__}: {e}")
                func_logger.debug(f"Traceback:\n{traceback.format_exc()}")
                raise
        
        return wrapper
    return decorator


def log_calculation(logger: logging.Logger, 
                   description: str, 
                   inputs: dict, 
                   result: Any,
                   log_level: int = logging.DEBUG):
    """
    Log an intermediate calculation with its inputs and result.
    
    Args:
        logger: Logger instance to use
        description: Description of the calculation
        inputs: Dictionary of input variables
        result: Result of the calculation
        log_level: Logging level to use (default: DEBUG)
    
    Usage:
        ema_value = calculate_ema(prices, period)
        log_calculation(logger, "EMA calculation", 
                       {"prices_count": len(prices), "period": period}, 
                       ema_value)
    """
    input_strs = [f"{k}={_format_value(v)}" for k, v in inputs.items()]
    input_str = ", ".join(input_strs) if input_strs else "no inputs"
    logger.log(log_level, f"⚙️  CALC: {description} | Inputs: [{input_str}] → Result: {_format_value(result)}")


def log_state_change(logger: logging.Logger,
                     component: str,
                     old_state: Any,
                     new_state: Any,
                     reason: str = "",
                     log_level: int = logging.INFO):
    """
    Log a state change in the trading bot.
    
    Args:
        logger: Logger instance to use
        component: Name of the component (e.g., "StateManager", "Strategy")
        old_state: Previous state value
        new_state: New state value
        reason: Optional reason for the state change
        log_level: Logging level to use (default: INFO)
    
    Usage:
        log_state_change(logger, "StateManager", "FLAT", "LONG_1", "Buy order filled")
    """
    reason_str = f" | Reason: {reason}" if reason else ""
    logger.log(log_level, f"🔄 STATE_CHANGE: {component} | {_format_value(old_state)} → {_format_value(new_state)}{reason_str}")


def log_decision(logger: logging.Logger,
                decision_point: str,
                condition: str,
                result: bool,
                details: dict = None,
                log_level: int = logging.DEBUG):
    """
    Log a decision point in the trading logic.
    
    Args:
        logger: Logger instance to use
        decision_point: Name of the decision point
        condition: Description of the condition being evaluated
        result: Result of the decision (True/False)
        details: Optional dictionary with additional details
        log_level: Logging level to use (default: DEBUG)
    
    Usage:
        log_decision(logger, "Signal Generation", "EMA fast > EMA slow", 
                    ema_fast > ema_slow, {"fast": ema_fast, "slow": ema_slow})
    """
    result_icon = "✓" if result else "✗"
    details_str = ""
    if details:
        detail_strs = [f"{k}={_format_value(v)}" for k, v in details.items()]
        details_str = f" | Details: [{', '.join(detail_strs)}]"
    
    logger.log(log_level, f"🤔 DECISION: {decision_point} | {condition} → {result_icon} {result}{details_str}")


def log_execution_step(logger: logging.Logger,
                       step_name: str,
                       description: str,
                       data: dict = None,
                       log_level: int = logging.DEBUG):
    """
    Log an execution step in a multi-step process.
    
    Args:
        logger: Logger instance to use
        step_name: Name of the step
        description: Description of what's happening
        data: Optional dictionary with relevant data
        log_level: Logging level to use (default: DEBUG)
    
    Usage:
        log_execution_step(logger, "Step 1", "Fetching market data", 
                          {"symbol": "SPY", "timeframe": "5Min"})
    """
    data_str = ""
    if data:
        data_strs = [f"{k}={_format_value(v)}" for k, v in data.items()]
        data_str = f" | Data: [{', '.join(data_strs)}]"
    
    logger.log(log_level, f"📌 STEP: {step_name} - {description}{data_str}")



