

"""
Contract selection module for Alpaca multi-symbol trading.
Selects and validates trading symbols.
"""

import logging
import config

logger = logging.getLogger(__name__)

class ContractSelector:
    """Handles Alpaca asset selection and validation for multiple symbols."""
    def __init__(self, alpaca):
        """
        Initialize contract selector for Alpaca.
        Args:
            alpaca: Alpaca REST API object
        """
        self.alpaca = alpaca
        self.validated_symbols = {}

    def validate_symbol(self, symbol: str) -> bool:
        """
        Validate that a symbol is tradeable on Alpaca.
        
        Args:
            symbol: Symbol to validate
            
        Returns:
            bool: True if valid and tradeable, False otherwise
        """
        try:
            logger.info(f"Validating symbol {symbol} on Alpaca")
            asset = self.alpaca.get_asset(symbol)
            if not asset or not asset.tradable:
                logger.error(f"Asset {symbol} not found or not tradable on Alpaca")
                return False
            
            self.validated_symbols[symbol] = asset
            logger.info(f"✓ Symbol {symbol} validated (tradable: {asset.tradable})")
            return True
        except Exception as e:
            logger.error(f"Error validating symbol {symbol}: {e}")
            return False

    def validate_all_symbols(self) -> list:
        """
        Validate all symbols from config.
        
        Returns:
            list: List of valid, tradeable symbols
        """
        valid_symbols = []
        for symbol in config.SYMBOLS:
            if self.validate_symbol(symbol):
                valid_symbols.append(symbol)
            else:
                logger.warning(f"Skipping invalid symbol: {symbol}")
        
        if not valid_symbols:
            raise Exception("No valid symbols found to trade")
        
        logger.info(f"Validated {len(valid_symbols)} symbols: {', '.join(valid_symbols)}")
        return valid_symbols

    def find_front_month_contract(self):
        """
        For backward compatibility - validates a single symbol.
        Returns:
            str: The selected symbol
        Raises:
            Exception: If asset not found or not tradable
        """
        symbol = config.SYMBOLS[0] if config.SYMBOLS else 'SPY'
        try:
            logger.info(f"Searching for {symbol} asset on Alpaca")
            asset = self.alpaca.get_asset(symbol)
            if not asset or not asset.tradable:
                raise Exception(f"Asset {symbol} not found or not tradable on Alpaca")
            logger.info(f"Selected asset: {asset.symbol} (tradable: {asset.tradable})")
            return asset.symbol
        except Exception as e:
            logger.error(f"Error finding asset: {e}")
            raise


