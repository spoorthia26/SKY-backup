"""
Alpaca API connection management module.
Handles authentication and connection using API keys from .env.
"""

import os
from dotenv import load_dotenv
from alpaca_trade_api import REST
import logging

logger = logging.getLogger(__name__)

class AlpacaConnector:
    """Manages connection to Alpaca API."""
    def __init__(self):
        load_dotenv()
        self.api_key = os.getenv('ALPACA_API_KEY')
        self.api_secret = os.getenv('ALPACA_API_SECRET')
        self.base_url = os.getenv('ALPACA_BASE_URL', 'https://paper-api.alpaca.markets')
        self.alpaca = None
        self.is_connected_flag = False

    def connect(self) -> bool:
        """
        Connect to Alpaca API.
        Returns:
            bool: True if connection successful, False otherwise
        """
        try:
            self.alpaca = REST(self.api_key, self.api_secret, self.base_url)
            # Test connection by getting account info
            account = self.alpaca.get_account()
            logger.info(f"Connected to Alpaca. Account status: {account.status}")
            self.is_connected_flag = True
            return True
        except Exception as e:
            logger.error(f"Failed to connect to Alpaca: {e}")
            self.is_connected_flag = False
            return False

    def disconnect(self):
        """Disconnect from Alpaca (dummy for compatibility)."""
        self.alpaca = None
        self.is_connected_flag = False
        logger.info("Disconnected from Alpaca API")

    def is_connected(self) -> bool:
        """
        Check if connected to Alpaca API.
        Returns:
            bool: True if connected, False otherwise
        """
        return self.is_connected_flag

    def reconnect(self) -> bool:
        """
        Attempt to reconnect to Alpaca API.
        Returns:
            bool: True if reconnection successful, False otherwise
        """
        logger.info("Attempting to reconnect to Alpaca API...")
        self.disconnect()
        return self.connect()

    def get_connection_status(self) -> dict:
        """
        Get current connection status information.
        Returns:
            dict: Status information
        """
        return {
            'connected': self.is_connected_flag,
            'base_url': self.base_url
        }
