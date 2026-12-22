# Flight planner

**Try it: [flight-trip-planner.streamlit.app](https://flight-trip-planner.streamlit.app)**

Describe a trip or fill in the form. The app checks every date combination that fits, checks each flight against your rules, and writes a day-by-day flight plan with booking links.

It works without any keys and without AI. Both are optional extras.

## Start it

**Windows:** double-click `start.bat`. The first start takes a minute or two.

**Mac or Linux** (Python 3.11 or newer):

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py --server.address localhost
```

## Where prices come from

| Site | Key | Good at | Watch out for |
|---|---|---|---|
| Kiwi.com | none | Fast, full details, bag prices | Often misses Delta and United. About 30 dates a minute. |
| Skiplagged | none | Often the cheapest | Only on your own computer, not online. About 10 dates a minute. Sometimes hides the flight home, so those fares are listed separately for you to check. |
| Google Flights (through SerpApi) | [free plan](https://serpapi.com/users/sign_up), 250 searches a month | Most complete. The only one that prices "land in one city, fly home from another" as one ticket. | Each date uses 1 search, plus 1 per flight followed up. The button shows the most it can use before you press it. |

Answers are saved for 24 hours, so repeating a search is instant and free. **Get fresh prices** asks again.

## The AI helper

The AI turns plain English into settings, answers questions about the trips found, and explains which one it would pick. It never searches or supplies facts: its settings go through the same checks as the form, and sentences with a price, date or time that isn't in the results are removed.

| Choice | Key | Notes |
|---|---|---|
| Free AI | none | Open models through [Kilo's public gateway](https://kilo.ai/docs/gateway/authentication). Limited per internet connection. May keep what you type and train on it. |
| Google Gemini | [free key](https://aistudio.google.com/apikey) | No card needed |
| Groq | [free key](https://console.groq.com/keys) | Very fast |
| OpenRouter | [free key](https://openrouter.ai/settings/keys) | Many models, about 50 free messages a day |
| Claude | [paid key](https://platform.claude.com/settings/keys) | Or sign in without a key (below) |
| OpenAI | [paid key](https://platform.openai.com/api-keys) | |
| Your own AI server | none | Private, no limits. Works with llama.cpp, llama-swap, LM Studio, vLLM and others (below). |
| Ollama | none | The easiest way to run an AI on your own computer if you have none yet. Needs a graphics card with about 8 GB. |
| Any OpenAI-style service | depends | Enter its address in the sidebar |

The sidebar shows the steps for getting each key.

### Your own AI server

Add these lines to `.env` and it becomes the first choice in the sidebar:

```
LOCAL_AI_URL=http://127.0.0.1:8080/v1
LOCAL_AI_MODEL=my-model
LOCAL_AI_START="C:\ai\llama-server.exe" -m "C:\ai\my-model.gguf" --port 8080
```

`LOCAL_AI_START` is optional. With it, the app starts your server when you send the first message, never before. It doesn't stop the server again.

To see how well your model does, run `python tests/try_ai.py local` (10 real requests), or add `--all` for sentences that use every single setting.

### Claude without a key

On your own computer:

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

## Keys

Paste a key in the sidebar to use it until you close the page. To keep it, put it in a file called `.env` next to `app.py`, or in the folder above:

```
SERPAPI_API_KEY=...
SERPAPI_API_KEY_2=...      # optional: used when the first one runs out
GEMINI_API_KEY=...         # or GROQ_, OPENROUTER_, ANTHROPIC_, OPENAI_API_KEY
```

Keys are never shown, logged or saved by the app. `.env` is read only when the page is opened on the same computer, and git ignores it.

## Put it online

The app is ready for [Streamlit Community Cloud](https://share.streamlit.io), which is free. You need a GitHub account and a Streamlit account.

1. [Create an empty repository on GitHub](https://github.com/new) called `flight-planner`, without a README. It can be private.
2. Send this folder to it. Git opens your browser to sign in the first time.

   ```
   git remote add origin https://github.com/YOUR-NAME/flight-planner.git
   git push -u origin main
   ```

3. On [share.streamlit.io](https://share.streamlit.io) choose **Create app**, then **Yup, I have an app**. Pick the repository, branch `main` and file `app.py`, and choose an address. Under **Advanced settings**, choose Python 3.12, the version this was tested with.
4. Press **Deploy** and wait a few minutes. If the repository is private, open the app's **Share** menu and choose **Make this app public**.

Changes you push later appear by themselves. The app goes to sleep after 12 hours without visitors, and the next visitor can wake it.

### What's different online

The free services limit each internet address, and all visitors would share the server's. So online, each visitor's own browser asks Kiwi.com and the free AI, and the server only checks the flights and writes the plan.

| | On your computer | Online |
|---|---|---|
| Kiwi.com and the free AI | Asked by the app | Asked by each visitor's browser |
| Skiplagged | Yes | No. [Its terms](https://skiplagged.com/terms) allow personal use only, and it refuses calls from web pages. |
| Google Flights and other AIs | Keys from `.env`, or pasted | Only keys the visitor pastes |
| Saved answers | On disk for 24 hours | In memory, for that visitor only |
| Your last trip | Comes back next time | Not kept |

To try the online version on your own computer, set `FLIGHT_PLANNER_PUBLIC=1` before starting it. Set it on a server of your own too, so a `.env` file there is never used for visitors.

## Good to know

- Prices are per search and change through the day. The booking page has the final one.
- "Work days missed" counts your work days between leaving and landing back home, minus your days off. Leaving after work doesn't count that day.
- If a search has more dates than the limit under **Search size**, an even spread is checked and your favorite dates go first.

## For developers

```
planner/spec.py       every setting, in one list: the form, the AI prompt and the checks all read it
planner/sources/      one file per flight site
planner/rules.py      checks each flight against the settings
planner/engine.py     asks the sites in the background
planner/web.py        asks through the visitor's browser (online only)
planner/plan.py       the plan written without AI
planner/ai.py         the AI helper
ui/                   the screens
ui/courier.py         carries questions to the visitor's browser and answers back
```

Tests need no internet and spend nothing:

```
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest -q
```

`python tests/try_ai.py` scores the app's two main free AI models on 10 real requests, using about 20 requests of your free allowance. `python tests/try_ai.py gemini YOUR_KEY` scores another service.
