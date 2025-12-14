import google.generativeai as genai

# 🔑 HARD-CODED API KEY (for testing only)
genai.configure(api_key="AIzaSyArwzrwSUUFh70smyDOg4pNqsfwM4lwFew")

# ✅ Use Gemma model (no billing required)
model = genai.GenerativeModel("gemma-3-2b")

print("Calling model...")

try:
    response = model.generate_content(
        "Explain artificial intelligence in 2 simple sentences."
    )
    print("✅ SUCCESS")
    print(response.text)

except Exception as e:
    print("❌ ERROR")
    print(type(e).__name__)
    print(e)
