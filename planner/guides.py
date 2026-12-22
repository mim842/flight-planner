"""The AI services the app can use, and how to get a key for each one."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .keys import find


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    style: str                      # openai (chat/completions), ollama or claude
    base: str = ""
    env: tuple = ()                 # names this key may have in a .env file
    needs_key: bool = True
    local_only: bool = False        # only offered when the page is opened on this computer
    prefer: tuple = ()              # model name patterns, best first
    about: str = ""
    privacy: str = ""
    key_page: str = ""
    steps: tuple = ()
    local_tip: str = ""             # shown under the steps when the page is opened on this computer
    wait: str = "usually a few seconds"
    model: str = ""                 # for "local": the model to use, and the command that starts the server
    start: str = ""
    web: object = field(default=None, compare=False)        # the visitor's browser (planner/web.py) if it does the asking

    @property
    def short(self) -> str:
        return "The free AI" if self.id == "kilo" else "Ollama" if self.id == "ollama" else \
            "Your AI service" if self.id == "custom" else "Your local AI" if self.id == "local" else self.name.split(" (")[0]


PROVIDERS = {p.id: p for p in (
    Provider(
        "kilo", "Free AI, no key needed", "openai", "https://api.kilo.ai/api/gateway", needs_key=False,
        about="Free open models through Kilo's public gateway. Limited per internet connection, and slower at busy times.",
        privacy="Free models may keep what you type and use it for training. Don't enter names, passport numbers or "
                "anything private. By using it you accept [Kilo's terms](https://kilo.ai/terms).",
        wait="usually 10 to 40 seconds"),
    Provider(
        "gemini", "Google Gemini (free key)", "openai", "https://generativelanguage.googleapis.com/v1beta/openai",
        env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        prefer=(r"gemini-[\d.]+-flash$", r"gemini-[\d.]+-flash-lite$", r"gemini-.*flash"),
        about="Good quality and free for personal use. No card needed.",
        privacy="On the free plan, Google may use what you type to improve its products.",
        key_page="https://aistudio.google.com/apikey",
        steps=("Open [Google AI Studio](https://aistudio.google.com/apikey) and sign in with a Google account.",
               "Choose **Create API key**. Accept the default project if it asks.",
               "Copy the key and paste it above.")),
    Provider(
        "groq", "Groq (free key)", "openai", "https://api.groq.com/openai/v1", env=("GROQ_API_KEY",),
        prefer=(r"gpt-oss-120b", r"gpt-oss", r"llama.*70b", r"qwen"),
        about="Very fast open models. The free plan allows a few messages a minute.",
        privacy="Messages go to Groq's servers.",
        key_page="https://console.groq.com/keys",
        steps=("Open the [Groq console](https://console.groq.com/keys) and sign in with Google, GitHub or email.",
               "Choose **Create API Key** and give it any name.",
               "Copy the key straight away (it's shown once) and paste it above.")),
    Provider(
        "openrouter", "OpenRouter (free key)", "openai", "https://openrouter.ai/api/v1", env=("OPENROUTER_API_KEY",),
        prefer=(r"^openrouter/free$", r":free$"),
        about="One key for many models. Free models allow about 50 messages a day.",
        privacy="Free models may keep what you type.",
        key_page="https://openrouter.ai/settings/keys",
        steps=("Open [OpenRouter keys](https://openrouter.ai/settings/keys) and sign in.",
               "Choose **Create API Key** and give it any name.",
               "Copy the key and paste it above. Models ending in `:free` cost nothing.")),
    Provider(
        "claude", "Claude (paid key)", "claude", env=("ANTHROPIC_API_KEY",),
        prefer=("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"),
        about="Strong at reading long, detailed requests. Pay per use; this is separate from a claude.ai plan.",
        privacy="Messages go to Anthropic. Claude Opus 5.6 keeps them for 30 days.",
        key_page="https://platform.claude.com/settings/keys",
        steps=("Open the [Claude Console](https://platform.claude.com/settings/keys) and sign in or create an account.",
               "Add a little credit under [Billing](https://platform.claude.com/settings/billing).",
               "Under **API keys**, create a key, copy it and paste it above."),
        local_tip="Or skip the key: sign in once with `ant auth login` "
                  "([get the ant tool](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)) and leave "
                  "the box empty."),
    Provider(
        "openai", "OpenAI (paid key)", "openai", "https://api.openai.com/v1", env=("OPENAI_API_KEY",),
        prefer=(r"^gpt-[\d.]+-mini$", r"^gpt-[\d.]+$", r"^gpt-4o-mini$"),
        about="Pay per use; this is separate from a ChatGPT plan.",
        privacy="Messages go to OpenAI.",
        key_page="https://platform.openai.com/api-keys",
        steps=("Open [OpenAI API keys](https://platform.openai.com/api-keys) and sign in.",
               "Add credit under **Billing** if the account has none.",
               "Choose **Create new secret key**, copy it and paste it above.")),
    Provider(
        "ollama", "Ollama (on this computer)", "ollama", "http://localhost:11434", needs_key=False, local_only=True,
        prefer=(r"qwen3", r"gpt-oss", r"gemma", r"llama", r"mistral"),
        about="Free and fully private: the AI runs on your own computer. Works best with a graphics card with 8 GB or more.",
        privacy="Nothing you type leaves this computer.", wait="up to a minute, longer the first time",
        steps=("Install [Ollama](https://ollama.com/download).",
               "Open a terminal and run `ollama pull qwen3.5:9b` (a 6.6 GB download).",
               "Come back and press **Check connection**.")),
    Provider(
        "custom", "Another OpenAI-style service", "openai", needs_key=False, local_only=True,
        about="Any service with an OpenAI-compatible address, such as LM Studio (http://localhost:1234/v1).",
        privacy="Messages go to the address you enter."),
    Provider(
        "local", "Local AI on this computer", "openai", needs_key=False, local_only=True,
        about="Your own AI server, set up in the .env file. Free, with no limits.",
        privacy="Nothing you type leaves this computer.", wait="up to a minute, longer the first time"),
)}


def own_server(env: dict) -> Provider | None:
    """The person's own AI server, if the .env file names one: LOCAL_AI_URL, LOCAL_AI_MODEL and LOCAL_AI_START."""
    url, model = find(("LOCAL_AI_URL",), env).rstrip("/"), find(("LOCAL_AI_MODEL",), env)
    if not url:
        return None
    return replace(PROVIDERS["local"], base=url, model=model, start=find(("LOCAL_AI_START",), env),
                   prefer=(f"^{re.escape(model)}$",) if model else ())

SERPAPI_PAGE = "https://serpapi.com/users/sign_up"
SERPAPI_STEPS = (
    "Create a free account at [SerpApi](https://serpapi.com/users/sign_up). The free plan has 250 searches a month.",
    "Confirm your email and phone number if it asks.",
    "Copy your key from [Your Private API Key](https://serpapi.com/manage-api-key) and paste it above.",
)
