
import requests

BASE_URL = "http://127.0.0.1:5000"

video_url = input("Paste YouTube URL: ")

# Load video
print("\nLoading video...")

response = requests.post(
    f"{BASE_URL}/youtube/load",
    json={"url": video_url}
)

data = response.json()

print(data)

if not response.ok:
    raise SystemExit("Video loading failed.")

# Ask question
question = input("\nAsk about the lecture: ")

print("\nGenerating AI answer...")

response = requests.post(
    f"{BASE_URL}/youtube/ask",
    json={"question": question}
)

data = response.json()

if response.ok:

    print("\n========== AI ANSWER ==========\n")
    print(data["answer"])

    print("\nVideo ID:", data["video_id"])
    print("Language:", data["language"])

else:

    print("\nERROR:", data.get("error"))
