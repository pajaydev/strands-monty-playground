"""Entry point: `uv run streamlit run app.py`."""

import streamlit as st

from lab.config import PUBLIC, REPO_URL

st.set_page_config(page_title="Monty Playground" if PUBLIC else "Strands + Monty Lab", page_icon="🧪",
                   layout="wide")

pages = [st.Page("lab/ui/playground.py", title="Playground", icon=":material/science:", default=True)]
if not PUBLIC:
    # The agent runs on the server's API keys and AWS credentials, so it's only offered locally.
    pages.append(st.Page("lab/ui/agent.py", title="Agent", icon=":material/smart_toy:", url_path="agent"))
page = st.navigation(pages)

with st.sidebar:
    st.caption("Built with [Strands Agents](https://github.com/strands-agents/sdk-python) and "
               "[Monty](https://github.com/pydantic/monty), a minimal, secure Python interpreter written in Rust.")
    if PUBLIC:
        st.info(f"🤖 There's also an AI agent that explores Hacker News by writing Monty code. "
                f"It needs your own API key, so [run it locally]({REPO_URL}#run).")

page.run()
