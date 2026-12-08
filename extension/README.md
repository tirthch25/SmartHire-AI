# SmartHire AI — Chrome Extension (Manifest V3)

Match open job postings on LinkedIn, Greenhouse, Lever, Ashby, Workday, or company careers pages directly against your SmartHire AI resumes.

## Load Locally in Chrome

1. Open `chrome://extensions` in Google Chrome.
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension/` folder from this repository.

## Features

- Sign in with your SmartHire AI account (defaults to `https://smarthire-ai-sigma.vercel.app`, with configurable custom server URL for local development).
- Pick any parsed PDF or DOCX resume.
- Click **Match Open Job Tab →** to extract the active job posting, compute your semantic ATS match score + missing keywords, **Pin to Tracker**, or jump directly into the **AI Resume Tailor Copilot**.
