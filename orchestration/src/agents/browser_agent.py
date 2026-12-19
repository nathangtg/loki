from __future__ import annotations

from src.agents.base_agent import BaseAgent
from src.tools.browser_tools import (
    BrowserClickTool,
    BrowserGetElementsTool,
    BrowserGetTextTool,
    BrowserNavigateTool,
    BrowserPressKeyTool,
    BrowserScreenshotTool,
    BrowserTypeTool,
    BrowserWaitTool,
)


class BrowserAgent(BaseAgent):
    def __init__(self):
        super().__init__()
        self.tools = {
            "navigate": BrowserNavigateTool(),
            "click": BrowserClickTool(),
            "type": BrowserTypeTool(),
            "press_key": BrowserPressKeyTool(),
            "get_text": BrowserGetTextTool(),
            "get_elements": BrowserGetElementsTool(),
            "wait": BrowserWaitTool(),
            "screenshot": BrowserScreenshotTool(),
        }
