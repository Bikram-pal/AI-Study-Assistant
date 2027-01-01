from groq import Groq
from dotenv import load_dotenv

load_dotenv()

client = Groq()

try:
    response = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[
            {
                "role": "user",
                "content": "Explain artificial intelligence in 3 sentences."
            }
        ],
        max_completion_tokens=200
    )

    print("\nGROQ CONNECTION SUCCESSFUL!\n")
    print(response.choices[0].message.content)

except Exception as e:
    print("\nGROQ CONNECTION FAILED!")
    print(e)