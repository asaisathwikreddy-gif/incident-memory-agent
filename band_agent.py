
import asyncio
import json
import logging
import re

from band import Agent, configure_logging
from band.adapters import LangGraphAdapter
from langgraph.graph import StateGraph, START, END, MessagesState
from langgraph.checkpoint.memory import InMemorySaver
from band.runtime.formatters import strip_leading_mentions

from memory import search_incident

configure_logging(logging.INFO)


def extract_message(content):
    for line in content.splitlines():
        line = line.strip()

        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)

                if "sender_id" in data and "content" in data:
                    return data["sender_id"], data["content"]

            except json.JSONDecodeError:
                continue

    return None, None


def clean_text(text):
    # Remove date information before checking duplicates
    text = re.sub(r"\s*\|\s*When:.*$", "", text)
    return text.strip()


def incident_id(text):
    match = re.search(r"\bINC\d+\b", text, re.IGNORECASE)
    return match.group(0).upper() if match else None


def calculate_score(query, text):
    stopwords = {
        "the", "is", "was", "a", "an", "in",
        "on", "and", "to", "for", "of", "due"
    }

    query_words = {
        word for word in re.findall(r"[a-zA-Z0-9]+", query.lower())
        if word not in stopwords
    }

    text_words = set(
        re.findall(r"[a-zA-Z0-9]+", text.lower())
    )

    if not query_words:
        return 0

    return len(query_words & text_words) / len(query_words)


def graph_factory(band_tools):

    send_message = next(
        tool for tool in band_tools
        if tool.name == "band_send_message"
    )

    async def investigate(state: MessagesState):

        if not state["messages"]:
            return {"messages": []}

        raw_content = str(state["messages"][-1].content)
        sender, query = extract_message(raw_content)

        if not sender:
            logging.error("Could not extract sender or message")
            return {"messages": []}

        query = strip_leading_mentions(query).strip()

        if not query:
            answer = "Please provide an incident or error message."

        else:
            try:
                results = await search_incident(query)

                # Remove duplicate records
                unique_results = {}
                for item in results:
                    text = clean_text(item.text)

                    if text:
                        unique_results[text.lower()] = text

                incidents = list(unique_results.values())

                # Rank incidents by matching keywords
                ranked = sorted(
                    incidents,
                    key=lambda text: calculate_score(query, text),
                    reverse=True
                )

                matches = [
                    text for text in ranked
                    if calculate_score(query, text) >= 0.20
                ]

                if not matches:
                    answer = (
                        "NO MATCHING PREVIOUS INCIDENT FOUND.\n\n"
                        "This error does not have a sufficiently "
                        "relevant match in stored incident memory."
                    )

                else:
                    best_match = matches[0]
                    best_id = incident_id(best_match)

                    answer = "MATCHING PREVIOUS INCIDENTS\n\n"

                    for text in matches[:3]:
                        answer += f"- {text}\n\n"

                    # Find a recorded solution for the same incident
                    solutions = []

                    if best_id:
                        for text in incidents:
                            if (
                                incident_id(text) == best_id
                                and re.search(
                                    r"\bresolved by\b|\bfixed by\b",
                                    text,
                                    re.IGNORECASE
                                )
                            ):
                                solutions.append(text)

                    if solutions:
                        answer += "RECOMMENDED PREVIOUS SOLUTION\n\n"

                        for solution in solutions:
                            answer += f"- {solution}\n"

                    else:
                        answer += (
                            "NO RECORDED SOLUTION FOUND "
                            "FOR THE BEST MATCH.\n"
                        )

                    answer += (
                        "\nNote: This is a recommendation based on "
                        "previous incidents. No automatic fix was executed."
                    )

            except Exception:
                logging.exception("HINDSIGHT SEARCH FAILED")

                answer = (
                    "Sorry, I could not retrieve previous incidents. "
                    "Please try again."
                )

        try:
            result = await send_message.ainvoke({
                "content": answer,
                "mentions": [sender]
            })

            logging.info("BAND SEND RESULT: %s", result)

        except Exception:
            logging.exception("BAND MESSAGE FAILED")
            raise

        return {"messages": []}

    builder = StateGraph(MessagesState)
    builder.add_node("investigate", investigate)
    builder.add_edge(START, "investigate")
    builder.add_edge("investigate", END)

    return builder.compile(checkpointer=InMemorySaver())


async def main():

    adapter = LangGraphAdapter(
        graph_factory=graph_factory
    )

    agent = Agent.from_config(
        "my_agent",
        adapter=adapter
    )

    await agent.run()


if __name__ == "__main__":
    asyncio.run(main())
