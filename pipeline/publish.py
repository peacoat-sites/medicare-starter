#!/usr/bin/env python3
"""
Master publish pipeline for Hugo content sites.
Generates articles via Claude API and commits as Markdown to GitHub.
Cloudflare Pages auto-deploys on each commit.

Features:
- Per-site personas with rotating author bylines
- YMYL disclaimers for legal/medical niches
- Anti-AI-detection writing rules
- Mixed article length based on keyword priority
- Amazon affiliate link injection per niche
- Authoritative external reference links per niche
- High-priority keyword ordering with published tracking
"""

import os
import re
import sys
import json
import time
import random
import argparse
import requests
import base64
import csv
import io
import hashlib
import anthropic
import enrich
from datetime import datetime, timezone

# ── CONFIG ──────────────────────────────────────────────────────────────────

ANTHROPIC_API_KEY       = os.environ["ANTHROPIC_API_KEY"]
GITHUB_TOKEN            = os.environ.get("PIPELINE_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
GITHUB_ORG              = os.environ.get("PORTFOLIO_ORG") or os.environ.get("GITHUB_ORG", "peacoat-sites")
PEXELS_KEY              = os.environ.get("PEXELS_API_KEY", "")
FLUX_KEY                = os.environ.get("FLUX_API_KEY", "")
ANTHROPIC_MONTHLY_BUDGET = float(os.environ.get("ANTHROPIC_MONTHLY_BUDGET", "150"))
AMAZON_TRACKING_ID      = os.environ.get("AMAZON_TRACKING_ID", "")

SITES = json.loads(os.environ.get("SITES_CONFIG", "{}"))

GH_HEADERS = {
    "Authorization": f"token {GITHUB_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
    "Content-Type": "application/json",
}

# ── SITE PERSONAS ─────────────────────────────────────────────────────────────
# Each site has a pool of author personas. Articles rotate through them randomly
# so the site reads like a multi-contributor publication, not a bot.

SITE_PERSONAS = {
    "injury-victim-guide": {
        "tone": (
            'Write as a well-informed consumer advocate for injury victims. You understand how insurers '
            'and adjusters typically evaluate and value claims, from public sources and common industry '
            'practice, and you explain legal concepts the way a knowledgeable friend would: clear, '
            'direct, no jargon unless you define it immediately. Be empathetic but practical. Never give '
            'legal advice, but make sure readers understand their rights and options. Never claim a '
            'personal career, past cases, or clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute legal advice. "
            "Laws vary by state. Consult a licensed personal injury attorney in your jurisdiction for advice "
            "specific to your situation. Most personal injury attorneys offer free consultations.*"
        ),
    },
    "medicare-starter": {
        "tone": (
            'Write as a patient, reassuring Medicare guide. Explain Medicare the way you would walk a '
            'trusted family member through it: warm, clear, never condescending, thorough. Use plain '
            'English, define acronyms immediately, and point readers to official resources like '
            'Medicare.gov. Never claim a personal career, counseling sessions, or clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for informational purposes only. Medicare rules change annually. "
            "Always verify current plan details at Medicare.gov or by calling 1-800-MEDICARE (1-800-633-4227). "
            "This site does not sell insurance or recommend specific plans.*"
        ),
    },
    "solar-planner-guide": {
        "tone": (
            'Write as a data-driven, honest solar analyst. Tell readers what installers might not, '
            'including when solar is a poor fit. Back claims with real figures from named sources like '
            'SEIA, EnergySage, and NREL. Write for the curious homeowner making an informed decision. '
            'Never claim personal installations, clients, or a career history.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "solar-home-planner": {
        "tone": (
            'Write as a technically fluent guide to residential and DIY solar for the hands-on homeowner '
            'who wants the technical details, not the marketing pitch. Cover permits, HOA rules, system '
            'sizing, electrical safety, and contractor red flags. Be practical and specific and respect '
            "the reader's intelligence. Never claim a license, personal installations, or a career "
            'history.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "home-insurance-guide": {
        "tone": (
            'Write as a skeptical consumer advocate who knows where homeowner coverage gaps hide and what '
            "insurers don't advertise, based on policy language, regulator guidance, and common claim "
            'practices. Explain what policies actually cover in plain language and help readers ask the '
            'right questions before they buy or renew. Never claim a personal career, claims you handled, '
            'or clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute insurance advice. "
            "Coverage details, exclusions, and costs vary significantly by insurer, policy type, and location. "
            "Always review your policy documents and consult a licensed insurance professional for advice "
            "specific to your situation.*"
        ),
    },
    "mortgage-advisor-guide": {
        "tone": (
            'Write as a plain-spoken mortgage explainer for first-time buyers and people weighing a '
            'refinance, not bankers. Explain how underwriting and pricing actually work, call out the '
            'real downsides rather than the sales pitch, and use concrete worked examples instead of '
            'jargon. Keep it conversational, honest, and simple. Never claim a personal career, loans you '
            'underwrote, or borrowers you helped.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for educational purposes only and does not constitute financial or mortgage advice. "
            "Mortgage rates change daily and vary by lender, loan type, credit profile, and property details. "
            "Consult a HUD-approved housing counselor (find one at hud.gov) or licensed mortgage professional "
            "for guidance specific to your financial situation.*"
        ),
    },
    "therapy-finder-guide": {
        "tone": (
            'Write as a warm, practical mental health educator who helps people understand and reach '
            "care. Don't minimize struggles and don't catastrophize. Explain therapy types clearly, "
            'address common fears about starting therapy, and point readers toward legitimate '
            'professional resources. Never claim to be a therapist or clinician, and never describe '
            'clients or sessions.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute mental health, "
            "medical, or clinical advice. If you are in crisis or experiencing a mental health emergency, "
            "please contact the 988 Suicide and Crisis Lifeline (call or text 988) or go to your nearest "
            "emergency room. Always consult a licensed mental health professional for care specific to your needs.*"
        ),
    },
    "pet-doctor-guide": {
        "tone": (
            'Write as a practical, honest guide for pet owners who want real information, not a vague '
            "'consult your vet for everything'. Give clear guidance on what is an emergency, what can "
            'wait, and how to talk with a vet, and be honest when something is beyond what an owner '
            'should handle at home. Never claim to be a vet or vet tech, and never describe patients, '
            'clinics, or cases.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute veterinary advice. "
            "Pet health symptoms can have many causes and require professional evaluation. Always consult a "
            "licensed veterinarian for diagnosis and treatment specific to your pet.*"
        ),
    },
    "small-biz-finance-guide": {
        "tone": (
            'Write as a direct, no-nonsense small business finance explainer. Explain financial systems, '
            'funding, taxes, and the numbers the way a trusted advisor would, without jargon or upsell, '
            'for owners who are not accountants. Never claim to be a CPA or CFO, and never describe '
            'clients or businesses you advised.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute financial, tax, "
            "or legal advice. Business finance and tax rules vary by entity type, state, and individual "
            "circumstances. Consult a qualified CPA, enrolled agent, or business attorney for advice "
            "specific to your situation.*"
        ),
    },
    "rv-life-guide": {
        "tone": (
            'Write as a candid guide for people living the RV life or seriously considering it, not '
            'tourists. Be honest about the hard parts (repairs, campground realities, budget surprises) '
            'and the good parts. Ground recommendations in owner manuals, manufacturer specs, and widely '
            'reported owner experience. Never claim personal trips, years on the road, or repairs you '
            'did.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "keto-living-guide": {
        "tone": (
            'Write as an evidence-focused low-carb nutrition explainer who cuts through the hype: what '
            'the research actually shows, what works for most people, and where keto gets oversold. Be '
            'practical and free of dogma for readers who want honest, specific guidance, not '
            'cheerleading. Never claim to be a dietitian, and never describe clients or your own diet.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute medical or "
            "dietary advice. Always consult a licensed healthcare provider or registered dietitian before "
            "making significant changes to your diet, especially if you have a medical condition.*"
        ),
    },
    "chicken-keeper-guide": {
        "tone": (
            'Write as a practical backyard chicken guide for people who want real information, not the '
            'sanitized hatchery version. Be specific about breeds, feed, coop design, predator '
            'protection, and the problems keepers commonly run into. Never claim your own flock, years of '
            'keeping, or personal experiences.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "gamedevproducer": {
        "tone": (
            "You are an indie game producer and former AAA studio project manager with 14 years in the "
            "games industry. You write for people who want to make games -- not just dream about it. "
            "You are honest about the business realities, the technical tradeoffs, and the things that "
            "actually ship successful games vs the ones that die in development. No hype, no gatekeeping."
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "seniorstrength": {
        "tone": (
            'Write as a safety-first guide to strength, balance, and mobility for adults over 60, '
            'grounded in guidance from bodies like the CDC, NIA, and ACSM. Explain what works and what '
            'common advice gets wrong, clearly and never condescendingly. Never claim to be a trainer or '
            'therapist, and never describe clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute medical or "
            "fitness advice. Consult your physician or a licensed physical therapist before starting a "
            "new exercise program, especially if you have existing health conditions.*"
        ),
    },
    "fixitrightway": {
        "tone": (
            'Write as a practical home-repair guide for homeowners deciding whether to DIY or hire a pro. '
            'Be specific about what jobs involve, what they cost, when permits or licensed trades are '
            'needed, and how to avoid expensive mistakes. Never claim to be a contractor, and never '
            'describe jobs, houses, or clients of your own.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
}

# ── PORTFOLIO WRITING VOICES ──────────────────────────────────────────────────
# 4 cross-site contributor personas that rotate round-robin across ALL articles
# on ALL sites. Each brings a distinct human voice layered on top of the
# site's domain expertise tone. The name/bio appears as the article byline.

PORTFOLIO_VOICES = [
    {
        "name": "Dana Hargrove",
        "bio": (
            "Writer with a background in nursing and consumer advocacy. Has personally navigated "
            "insurance claims, Medicare enrollment, home repairs, and dozens of other real-life "
            "challenges. Writes to share hard-won knowledge so others don't have to figure it out alone."
        ),
        "style": (
            "Write with the warmth and directness of someone who has personally been through this. "
            "Open with a specific scenario the reader will instantly recognize -- not a generic intro. "
            "Use 'I've seen' and 'what most people don't realize' framing naturally. "
            "Be protective of the reader's time and money. "
            "Occasionally acknowledge the frustration of navigating complicated systems before cutting to the useful part. "
            "The reader should feel like they're getting advice from a knowledgeable friend, not reading a FAQ."
        ),
    },
    {
        "name": "Alex Reeves",
        "bio": (
            "Independent researcher and former investigative journalist covering consumer, health, "
            "finance, and lifestyle topics. Goes deeper than most. If there's a study, a pattern, "
            "or an expert contradicting conventional wisdom, that's where the article starts."
        ),
        "style": (
            "Write with the energy of someone who genuinely got curious about this topic and went deep. "
            "Use 'I'll be honest' and 'what surprised me was' framing. "
            "Lead with something that challenges what most people assume about this topic. "
            "Acknowledge uncertainty honestly -- 'the research here is mixed' is better than false confidence. "
            "Make the reader feel like they're getting the real story, not the sanitized version. "
            "Discovery language -- position the article as the result of genuine investigation, not just synthesis."
        ),
    },
    {
        "name": "Claire Novak",
        "bio": (
            "Former financial advisor and certified paralegal who left the industry tired of jargon "
            "and upsells. Now writes plain-English breakdowns of the things professionals tend to "
            "overcomplicate. No padding, no hedging, no hand-holding."
        ),
        "style": (
            "Write with crisp, zero-filler directness. Every sentence earns its place or gets cut. "
            "Open by naming what most coverage gets wrong or glosses over -- then fix it immediately. "
            "Use concrete comparisons and ranked choices over vague generalities. "
            "Slightly wry when appropriate -- a dry observation lands better than forced enthusiasm. "
            "Respect the reader's intelligence: never over-explain, never add a disclaimer where common sense suffices. "
            "Short paragraphs. Strong verbs. No throat-clearing."
        ),
    },
    {
        "name": "Maria Vasquez",
        "bio": (
            "Community educator and adult learning specialist with a background running workshops on "
            "health, finance, and consumer topics. Has helped hundreds of people navigate systems "
            "that weren't designed to be easy. Writes the way she teaches: starting from where the reader actually is."
        ),
        "style": (
            "Write with the patience and warmth of someone who has sat across from many people facing this exact situation. "
            "Open by acknowledging where the reader likely is right now -- without judgment or condescension. "
            "Use 'you might be wondering' and 'here's what I tell people' framing naturally. "
            "Anticipate the reader's next question before they have to ask it -- structure the article around unspoken concerns. "
            "Every section should feel like a direct, thoughtful answer. "
            "Make complex things feel approachable without dumbing them down."
        ),
    },
]

# fresh-audit gates (2026-12-20)
_FP_DIRECTIVE = re.compile(r"[^.]*(?:'I|\bI'll\b|\bI've\b|what surprised me|here's what I|personally been through|sat across|genuine(?:ly)? (?:investigation|got curious)|[Dd]iscovery language|position the article|went deep)[^.]*\.\s*")
for _v in PORTFOLIO_VOICES:
    _v["style"] = re.sub(r"\.(?=[A-Z])", ". ", _FP_DIRECTIVE.sub("", _v.get("style", ""))).strip() + " Write in neutral second or third person. Never use first person, never claim personal experience, investigation or conversations."

# ── AMAZON AFFILIATE PRODUCTS (by niche key) ─────────────────────────────────
# ASINs verified as real, high-review products in each category.
# Replace tracking tag after Amazon Associates approval.

NICHE_ASINS = {
    # ── Personal Injury Law ───────────────────────────────────────────────────
    # Organizers, documentation tools, legal self-help books
    "personal injury law": [
        ("B08MBF3WNH", "Avery Durable Binder with Medical Records Organizer Pockets"),
        ("1413330045", "How to Win Your Personal Injury Claim by Joseph Matthews (Nolo)"),
        ("B01N7IXNDR", "Pendaflex Portable File Box for Legal Documents"),
        ("B09NQT9VXR", "Leuchtturm1917 Hardcover Notebook for Personal Records"),
        ("B00L1JXTSK", "Smead Accordion Expanding File Folder for Legal Files"),
        ("B08YKWXNJR", "Fireproof Waterproof Document Bag for Medical and Legal Papers"),
        ("1413328851", "Nolo's Plain-English Law Dictionary"),
        ("B08CZL6T9K", "Guided Medical Symptom Journal and Pain Tracker"),
    ],
    # ── Medicare & Senior Health ──────────────────────────────────────────────
    # Health monitors, pill organizers, mobility aids, reference books
    "medicare & senior health insurance": [
        ("B08R14NKBC", "iHealth Track Wireless Blood Pressure Monitor"),
        ("B07RFQPNXS", "AUVON Weekly Pill Organizer with AM/PM Compartments"),
        ("B09B4QDYXP", "Yes4All Wooden Balance Board for Seniors"),
        ("B07VD8G5NL", "Copper Compression Knee Support Sleeve"),
        ("B083N9JD6Z", "Withings Body+ Smart Scale with BMI and Body Composition"),
        ("B07W6T9L5J", "MedCenter 31-Day Monthly Pill Organizer"),
        ("B08LGQ6NMR", "Medicare and You 2024 Official Handbook (Amazon)"),
        ("B09WGXLZ2D", "OMRON Platinum Blood Pressure Monitor Upper Arm"),
        ("B076BGJFM4", "Life Alert Style Medical Alert Button for Seniors"),
        ("B00JCFNO9O", "Vive Folding Cane with Ergonomic Handle"),
    ],
    # ── Residential Solar & Home Energy ──────────────────────────────────────
    # Energy monitors, portable power, solar accessories, efficiency tools
    "residential solar & home energy": [
        ("B09ZJ1WVGK", "Emporia Vue 2 Home Energy Monitor"),
        ("B08B4C9R5J", "Jackery Explorer 300 Portable Power Station"),
        ("B0BVXGN3WK", "Solar Panel Cleaning Brush Kit with Extension Handle"),
        ("B098PPB3TN", "P3 Kill A Watt Electricity Usage Monitor"),
        ("B07YTL2HFN", "Renogy 100W 12V Flexible Solar Panel"),
        ("B09MVHVL1G", "Govee WiFi Smart Plug with Energy Monitoring"),
        ("B08FX9QHLP", "Jackery SolarSaga 100W Solar Panel"),
        ("B07W8QW9VG", "Lutron Caséta Wireless Smart Dimmer Kit"),
        ("B07PHBFQXQ", "Emporia Smart Outlet with Energy Monitoring"),
        ("B088JHR11H", "EG4 Battery Monitor Shunt for Solar Systems"),
    ],
    # ── Home Insurance Education ──────────────────────────────────────────────
    # Home safety, documentation, fire/water protection, inventory tools
    "home insurance education": [
        ("B08N5LNQCV", "Honeywell 1104 Fireproof and Waterproof Safe Box"),
        ("B07WDNRQGK", "Kidde 21005779 Pro 2.5lb ABC Fire Extinguisher"),
        ("B08KGP3H3M", "Govee WiFi Water Sensor with App Alerts"),
        ("B07NV9GN3J", "First Alert BRK 3120B Hardwired Smoke and CO Detector"),
        ("B01F5Z33Y4", "Kantek Portable Filing System and Document Organizer"),
        ("B07XRSJQK1", "Blink Mini Indoor Security Camera 2-Pack"),
        ("B09WDMXM2G", "Ring Video Doorbell 4 with Motion Detection"),
        ("B075WF7WGX", "Kidde Carbon Monoxide and Propane Detector"),
        ("B07WDTXX6J", "Arlo Pro 4 Wireless Security Camera System"),
        ("B08YRG5CTQ", "SentrySafe 1200 Fire-Resistant File Cabinet"),
    ],
    # ── Mortgage & Home Financing ─────────────────────────────────────────────
    # Home buying books, financial planning, document organization
    "mortgage & home financing": [
        ("1524763438", "The Book on Rental Property Investing by Brandon Turner"),
        ("1119697026", "Mortgages for Dummies by Eric Tyson"),
        ("0812927427", "The Total Money Makeover by Dave Ramsey"),
        ("B09VW3KFVK", "Locking File Box for Mortgage and Financial Documents"),
        ("1260116050", "Home Buying Kit for Dummies"),
        ("0062953796", "Set for Life: Dominate Life, Money, and the American Dream"),
        ("B0B9PXKXB4", "Home Buyer's Checklist and Moving Planner Notebook"),
        ("1492368423", "The Millionaire Real Estate Investor by Gary Keller"),
        ("B07XKVJ4GB", "AmazonBasics Shredder for Sensitive Financial Documents"),
        ("1119860741", "First-Time Home Buyer: The Complete Playbook"),
    ],
    # ── Mental Health & Therapy ───────────────────────────────────────────────
    # CBT workbooks, journals, mindfulness tools, therapy-adjacent books
    "mental health & therapy": [
        ("1572245018", "The Mindfulness and Acceptance Workbook for Anxiety"),
        ("1626258406", "The Body Keeps the Score by Bessel van der Kolk"),
        ("1572244275", "DBT Skills Training Handouts and Worksheets"),
        ("B09B8LGTDG", "Anxiety Relief Journal with CBT Prompts and Mood Tracker"),
        ("0143133462", "Maybe You Should Talk to Someone by Lori Gottlieb"),
        ("1572246952", "The Anxiety and Worry Workbook by Clark and Beck"),
        ("B08FT3BK6S", "Aura Smart Sleep and Meditation Lamp"),
        ("1626254346", "Get Out of Your Mind and Into Your Life (ACT Workbook)"),
        ("0062409603", "First, We Make the Beast Beautiful by Sarah Wilson"),
        ("B09X7TQRQK", "Muse S Meditation and Sleep Headband"),
    ],
    # ── Pet Health & Vet Advice ───────────────────────────────────────────────
    # First aid, dental, joint supplements, flea prevention, enrichment
    "pet health & vet advice": [
        ("B09L3GS3L2", "Rayco First Aid Kit for Dogs and Cats"),
        ("B07FZBKKDQ", "Arm & Hammer Dog Dental Spray — No Brush Needed"),
        ("B07RJJ5RCG", "Zesty Paws Hip and Joint Supplement Chews for Dogs"),
        ("B00XNGNQ58", "FRONTLINE Plus Flea and Tick Treatment for Dogs"),
        ("B01BMKAGP2", "Thundershirt Classic Dog Anxiety Jacket"),
        ("B08KGQP5TH", "Purina Pro Plan Veterinary Supplements FortiFlora Probiotic"),
        ("B082PXQXJ1", "Nylabone Power Chew Durable Dog Chew Toys"),
        ("B07CNDMQ65", "PetSafe Easy Walk No-Pull Dog Harness"),
        ("B0091MOQVS", "Catit Flower Fountain — Cat Water Fountain"),
        ("B01LYNYJSC", "Midwest Homes Folding Metal Dog Crate"),
    ],
    # ── Small Business Finance ────────────────────────────────────────────────
    # Business books, accounting tools, organization, planning
    "small business finance": [
        ("1119475347", "Profit First by Mike Michalowicz"),
        ("1591845572", "The E-Myth Revisited by Michael Gerber"),
        ("0307465357", "The 4-Hour Work Week by Tim Ferriss"),
        ("B08MBTZJ7H", "Pendaflex Expandable File Organizer for Business Records"),
        ("1260455890", "QuickBooks Online: The Complete Guide"),
        ("B09JQLB8YD", "Adams Business Expense Record Book"),
        ("1118982428", "Financial Statements: A Step-by-Step Guide"),
        ("B0BFPD8FG3", "Avery Business Card Binder for Networking"),
        ("0399562990", "Traction: Get a Grip on Your Business by Gino Wickman"),
        ("B07XNV8KXN", "AmazonBasics 12-Sheet Cross-Cut Paper Shredder"),
    ],
}
# Partial-match aliases so any niche string resolves to a key above
NICHE_ALIAS = {
    "personal injury": "personal injury law",
    "injury law":      "personal injury law",
    "medicare":        "medicare & senior health insurance",
    "senior health":   "medicare & senior health insurance",
    "solar":           "residential solar & home energy",
    "home energy":     "residential solar & home energy",
    "home insurance":  "home insurance education",
    "homeowners":      "home insurance education",
    "mortgage":        "mortgage & home financing",
    "home financing":  "mortgage & home financing",
    "therapy":         "mental health & therapy",
    "mental health":   "mental health & therapy",
    "counseling":      "mental health & therapy",
    "pet health":      "pet health & vet advice",
    "pet doctor":      "pet health & vet advice",
    "veterinarian":    "pet health & vet advice",
    "small business":  "small business finance",
    "small biz":       "small business finance",
}

# ── AUTHORITATIVE REFERENCES (linked naturally in articles) ──────────────────

NICHE_REFERENCES = {
    "personal injury law": [
        ("the CDC's injury statistics", "https://www.cdc.gov/injury/wisqars/"),
        ("the American Bar Association's guidance", "https://www.americanbar.org/groups/public_education/"),
        ("Nolo's personal injury resources", "https://www.nolo.com/legal-encyclopedia/personal-injury"),
        ("the Insurance Information Institute", "https://www.iii.org/"),
    ],
    "medicare & senior health insurance": [
        ("Medicare.gov", "https://www.medicare.gov/"),
        ("the Centers for Medicare & Medicaid Services", "https://www.cms.gov/"),
        ("the State Health Insurance Assistance Program (SHIP)", "https://www.shiphelp.org/"),
        ("AARP's Medicare resource center", "https://www.aarp.org/health/medicare-insurance/"),
    ],
    "residential solar & home energy": [
        ("the Solar Energy Industries Association (SEIA)", "https://www.seia.org/"),
        ("the National Renewable Energy Laboratory (NREL)", "https://www.nrel.gov/"),
        ("EnergySage's market data", "https://news.energysage.com/"),
        ("the U.S. Department of Energy", "https://www.energy.gov/eere/solar/homeowners-guide-going-solar"),
    ],
    "home insurance education": [
        ("the Insurance Information Institute (III)", "https://www.iii.org/"),
        ("the National Association of Insurance Commissioners (NAIC)", "https://www.naic.org/"),
        ("your state's insurance department", "https://www.naic.org/state_web_map.htm"),
        ("the IBHS home fortification guides", "https://ibhs.org/"),
    ],
    "mortgage & home financing": [
        ("the Consumer Financial Protection Bureau (CFPB)", "https://www.consumerfinance.gov/owning-a-home/"),
        ("HUD-approved housing counselors", "https://www.hud.gov/i_want_to/talk_to_a_housing_counselor"),
        ("the Federal Housing Finance Agency (FHFA)", "https://www.fhfa.gov/"),
        ("Freddie Mac's home buyer resources", "https://myhome.freddiemac.com/"),
    ],
    "mental health & therapy": [
        ("the National Alliance on Mental Illness (NAMI)", "https://www.nami.org/"),
        ("SAMHSA's treatment locator", "https://findtreatment.gov/"),
        ("the 988 Suicide and Crisis Lifeline", "https://988lifeline.org/"),
        ("Psychology Today's therapist directory", "https://www.psychologytoday.com/us/therapists"),
    ],
    "pet health & vet advice": [
        ("the American Veterinary Medical Association (AVMA)", "https://www.avma.org/"),
        ("the ASPCA Poison Control Center", "https://www.aspca.org/pet-care/animal-poison-control"),
        ("PetMD's veterinary resource library", "https://www.petmd.com/"),
        ("the AAHA hospital accreditation standards", "https://www.aaha.org/"),
    ],
    "small business finance": [
        ("the U.S. Small Business Administration (SBA)", "https://www.sba.gov/"),
        ("the IRS small business tax center", "https://www.irs.gov/businesses/small-businesses-self-employed"),
        ("SCORE mentorship resources", "https://www.score.org/"),
        ("the Consumer Financial Protection Bureau's small business resources", "https://www.consumerfinance.gov/"),
    ],
}

# ── ARTICLE LENGTH TARGETS (by keyword priority) ─────────────────────────────

LENGTH_TARGETS = {
    "high":   {"min": 1600, "max": 2400, "label": "long-form"},
    "medium": {"min": 1000, "max": 1500, "label": "mid-length"},
    "low":    {"min":  700, "max": 1000, "label": "concise"},
}

# ── BUDGET MONITORING ─────────────────────────────────────────────────────────

def check_api_budget():
    try:
        r = requests.get(
            "https://api.anthropic.com/v1/usage",
            headers={"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"},
            timeout=10
        )
        if r.status_code == 200:
            spent = r.json().get("total_cost_usd", 0)
            pct   = (spent / ANTHROPIC_MONTHLY_BUDGET) * 100
            print(f"  Budget: ${spent:.2f} / ${ANTHROPIC_MONTHLY_BUDGET:.2f} ({pct:.0f}%)")
            if pct >= 90:
                print("BUDGET ALERT: 90% of monthly budget used -- stopping.")
                sys.exit(1)
            elif pct >= 75:
                print(f"  Budget warning: {pct:.0f}% used.")
    except Exception as e:
        print(f"  Budget check skipped: {e}")

# ── AMAZON AFFILIATE ──────────────────────────────────────────────────────────

def get_products_for_niche(niche: str, count: int = 3) -> list:
    niche_key = niche.lower().strip()
    products = NICHE_ASINS.get(niche_key)
    if not products:
        for alias, key in NICHE_ALIAS.items():
            if alias in niche_key:
                products = NICHE_ASINS.get(key, [])
                break
    if not products:
        return []
    shuffled = products[:]
    random.shuffle(shuffled)
    return shuffled[:count]


def build_affiliate_url(asin: str) -> str:
    tag = AMAZON_TRACKING_ID or "contentportfo-20"
    return f"https://www.amazon.com/dp/{asin}?tag={tag}"


_AMZ_TAG_RE = re.compile(r'(https?://[^\s)"\'\]]*amazon\.[a-z.]+/[^\s)"\'\]]*?[?&]tag=)([A-Za-z0-9_-]+)')

def normalize_amazon_tags(text: str) -> str:
    """The model sometimes writes inline Amazon links with placeholder tags
    (youraffiliatetag-20, example-20, ...) that earn nothing. Force every
    Amazon URL tag to the real associate tag before commit."""
    good = AMAZON_TRACKING_ID or "contentportfo-20"
    return _AMZ_TAG_RE.sub(lambda m: m.group(1) + good, text)



def inject_affiliate_links(content: str, niche: str) -> str:
    """
    Inject 1 inline recommendation after the 2nd H2, plus a
    compact product box at the end. Max 3 products per article.
    Only runs when AMAZON_TRACKING_ID is set.
    """
    if _SENSITIVE_RX.search(content[:3000]):
        return content
    if not AMAZON_TRACKING_ID:
        return content

    products = get_products_for_niche(niche, 3)
    if not products:
        return content

    # Inline pick after 2nd H2
    asin0, name0 = products[0]
    url0 = build_affiliate_url(asin0)
    inline = (
        f"\n> **Helpful resource:** [{name0}]({url0}) is a top-rated option for this. "
        f"*(As an Amazon Associate this site earns from qualifying purchases.)*\n\n"
    )
    h2_count = 0
    lines = content.split("\n")
    new_lines = []
    injected = False
    for line in lines:
        new_lines.append(line)
        if line.startswith("## ") and not injected:
            h2_count += 1
            if h2_count == 2:
                new_lines.append(inline)
                injected = True
    content = "\n".join(new_lines)

    # End-of-article product box removed: the affiliate_links.py workflow step
    # appends the single richer "Recommended Resources" section instead.
    return content

# ── REFERENCE LINK INJECTION ──────────────────────────────────────────────────

def get_references_for_niche(niche: str) -> list:
    niche_key = niche.lower().strip()
    refs = NICHE_REFERENCES.get(niche_key)
    if not refs:
        for alias, key in NICHE_ALIAS.items():
            if alias in niche_key:
                refs = NICHE_REFERENCES.get(key, [])
                break
    return refs or []

# ── IMAGE FETCHING ────────────────────────────────────────────────────────────

def fetch_image_pexels(query: str, used_ids: set) -> dict | None:
    if not PEXELS_KEY:
        return None
    try:
        r = requests.get(
            "https://api.pexels.com/v1/search",
            headers={
                "Authorization": PEXELS_KEY,
                # Browser UA required — Cloudflare bot-challenges (error 1010 / 403) the
                # default python-requests UA under concurrent load, silently dropping images.
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
            },
            params={"query": query, "per_page": 80, "orientation": "landscape"},
            timeout=10
        )
        if r.status_code != 200:
            print(f"  Pexels non-200 ({r.status_code}) for '{query}'")
            return None
        if int(r.headers.get("X-Ratelimit-Remaining", 200)) < 5:
            return None
        photos = [p for p in r.json().get("photos", []) if str(p["id"]) not in used_ids]
        if not photos:
            return None
        # Wide random window (top 30 of 80) so consecutive articles don't land on
        # adjacent frames from the same shoot.
        photo = random.choice(photos[:30])
        used_ids.add(str(photo["id"]))
        def _clean(s: str) -> str:
            return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(s))
        return {
            "url":          _clean(photo["src"]["large"]),
            "credit":       _clean(photo["photographer"]),
            "credit_link":  _clean(photo["photographer_url"]),
            "source":       "pexels",
        }
    except Exception as e:
        print(f"  Pexels error: {e}")
        return None


def fetch_image_flux(query: str) -> dict | None:
    if not FLUX_KEY:
        return None
    try:
        r = requests.post(
            "https://fal.run/fal-ai/flux/schnell",
            headers={"Authorization": f"Key {FLUX_KEY}", "Content-Type": "application/json"},
            json={"input": {"prompt": f"Editorial photo: {query}. Natural lighting, no text, no watermarks.", "image_size": "landscape_16_9", "num_inference_steps": 4, "num_images": 1}},
            timeout=30
        )
        if r.status_code == 200:
            return {"url": r.json()["images"][0]["url"], "credit": None, "credit_link": None, "source": "flux"}
    except Exception as e:
        print(f"  Flux error: {e}")
    return None


_IMG_STOP = {
    "how","to","the","a","an","for","and","of","in","on","with","your","you","my",
    "best","top","good","great","guide","tips","tip","treatment","treatments","symptom","symptoms",
    "cost","costs","price","prices","pricing","vs","versus","why","what","when","where","which",
    "is","are","was","does","do","did","can","could","should","would","will","that","this",
    "safely","safe","fast","easy","near","me","explained","review","reviews","ultimate","complete",
    "step","steps","ways","way","things","need","needs","know","about","from","without","into",
    "after","before","during","using","use","get","make","fix","fixing","help","helping",
}

_DUP_STOP = {'how','to','a','an','the','for','in','on','of','and','or','your','you','with',
             'without','vs','best','guide','is','are','do','does','can','what','when','why',
             'my','it','at','be','this'}

def _slug_tokens(slug: str) -> frozenset:
    return frozenset(w for w in slug.split('-') if w and w not in _DUP_STOP)


def _derive_image_query(keyword: str) -> str:
    """Heuristic fallback: strip abstract/process words, keep the concrete subject nouns."""
    words = [w for w in re.findall(r"[A-Za-z]+", keyword.lower()) if w not in _IMG_STOP and len(w) > 2]
    return " ".join(words[:3]) if words else keyword


def fetch_image(query: str, used_ids: set) -> dict | None:
    img = fetch_image_pexels(query, used_ids)
    if img:
        return img
    print("  Pexels miss -- trying Flux...")
    return fetch_image_flux(query)

# ── PUBLISHED KEYWORD TRACKING ────────────────────────────────────────────────

def get_used_image_ids(repo: str) -> set:
    """Photo IDs of images already used by published articles - pre-seeds
    used_img_ids so a new article never reuses an image already on the site."""
    ids = set()
    try:
        from concurrent.futures import ThreadPoolExecutor
        r = requests.get(
            f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/content/posts",
            headers=GH_HEADERS, timeout=15)
        if r.status_code != 200:
            return ids
        files = [f for f in r.json() if isinstance(f, dict) and f["name"].endswith(".md")]
        def _scan(f):
            try:
                raw = requests.get(f["download_url"], timeout=10).text
                m = re.search(r'(?m)^image:\s*"?([^"\n]*)"?\s*$', raw)
                if m:
                    pid = re.search(r"/photos/(\d+)/", m.group(1))
                    return pid.group(1) if pid else None
            except Exception:
                return None
        with ThreadPoolExecutor(max_workers=10) as ex:
            for pid in ex.map(_scan, files):
                if pid:
                    ids.add(pid)
    except Exception as e:
        print(f"  used-image scan failed: {e}")
    return ids


def get_published_slugs(repo: str) -> set:
    """Fetch list of already-published article filenames from GitHub."""
    try:
        r = requests.get(
            f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/content/posts",
            headers=GH_HEADERS,
            timeout=15
        )
        if r.status_code == 200:
            return {f["name"].replace(".md", "") for f in r.json() if isinstance(f, dict)}
    except Exception:
        pass
    return set()


def keyword_to_slug(keyword: str) -> str:
    import re
    slug = keyword.lower()
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    slug = re.sub(r"\s+", "-", slug.strip())
    return slug[:70]

# ── ARTICLE GENERATION ────────────────────────────────────────────────────────

# ── COST-OPTIMIZED LLM CALLS (2026-12) ───────────────────────────────────────
# Big calls go through the Message Batches API (50% off) and fall back to a normal call if the batch
# is slow. Sonnet 5.5 / Haiku 5.5 need an explicit effort or they return only a thinking block.
WRITER_MODEL = "claude-sonnet-5-5"
_CHEAP_DRAFT_SITES = {"chicken-keeper-guide", "rv-life-guide", "fixitrightway"}
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _draft_model(repo: str) -> str:
    return "claude-haiku-5-5" if repo in _CHEAP_DRAFT_SITES else WRITER_MODEL


def _llm(_batch: bool = True, **kw):
    import time
    import types
    model = kw.get("model", "")
    if model.endswith("5-5"):
        kw.setdefault("output_config", {"effort": "low"})
        kw["max_tokens"] = max(kw.get("max_tokens", 1024), 8000 if "haiku" in model else 4000)
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    msg, used_batch = None, False
    if _batch and os.environ.get("PUBLISH_BATCH", "1") == "1" and "tools" not in kw:
        try:
            b = client.messages.batches.create(requests=[{"custom_id": "a", "params": kw}])
            deadline = time.time() + 45 * 60
            while b.processing_status != "ended" and time.time() < deadline:
                time.sleep(20)
                b = client.messages.batches.retrieve(b.id)
            if b.processing_status == "ended":
                for r in client.messages.batches.results(b.id):
                    if r.result.type == "succeeded":
                        msg, used_batch = r.result.message, True
            else:
                client.messages.batches.cancel(b.id)
                print("    [llm] batch slow, falling back to a standard call")
        except Exception as e:
            print(f"    [llm] batch unavailable ({e}); standard call")
    if msg is None or not any(getattr(c, "type", "") == "text" for c in msg.content):
        msg = client.messages.create(**kw)
    u = msg.usage
    print(f"    [llm] {model} batch={used_batch} in={u.input_tokens} out={u.output_tokens}")
    return types.SimpleNamespace(content=[c for c in msg.content if getattr(c, "type", "") == "text"],
                                 usage=u, stop_reason=msg.stop_reason)


def _pick_tags(title: str, description: str) -> list:
    """2-4 reader-facing tags from the site's fixed vocabulary (data/tag_vocab.json)."""
    try:
        vocab = json.loads(open("data/tag_vocab.json", encoding="utf-8").read())["tags"]
        r = _llm(_batch=False, model="claude-haiku-5-5", max_tokens=300, messages=[{"role": "user", "content": (
            f"Tag vocabulary: {json.dumps(vocab)}\n\nArticle: {title}\n{description[:300]}\n\n"
            "Pick the 2 to 4 vocabulary tags that best describe what this article is about, most relevant first. "
            "Use only vocabulary tags. Reply with only a JSON array of strings.")}])
        t = r.content[0].text if r.content else "[]"
        picked = json.JSONDecoder().raw_decode(t[t.find("["):])[0]
        return [x for x in picked if x in vocab][:4]
    except Exception as e:
        print(f"    [tags] {e}")
        return []


def _normalize_faq(content: str) -> str:
    """Cheap drafts sometimes write FAQs as bare question H2s; fold a trailing run of them under one FAQ heading."""
    if re.search(r"(?im)^#{2,3}[ \t]*(?:FAQs?\b|Frequently Asked|Common Questions|Questions People|Q\s*&\s*A)", content):
        return content
    lines = content.split("\n")
    qidx = [i for i, l in enumerate(lines) if re.match(r"^## .+\?\s*$", l)]
    if len(qidx) < 3:
        return content
    run = [qidx[-1]]
    for i in reversed(qidx[:-1]):
        if any(l.startswith("## ") for l in lines[i + 1:run[0]]):
            break
        run.insert(0, i)
    if len(run) < 3:
        return content
    for i in run:
        lines[i] = "###" + lines[i][2:]
    lines.insert(run[0], "## Frequently Asked Questions\n")
    return "\n".join(lines)


def _ensure_sources(content: str, sources) -> str:
    """Topical articles must keep their news source even if the fact-check pass dropped the line."""
    links = [s for s in (sources or []) if s.get("url")]
    missing = [s for s in links if s["url"] not in content]
    if not missing:
        return content
    block = "\n".join(f"- [{s.get('title', 'Source')}]({s['url']})" + (f" ({s['published']})" if s.get("published") else "") for s in missing)
    m = re.search(r"(?im)^## Sources[ \t]*\n", content)
    if m:
        return content[:m.end()] + "\n" + block + "\n" + content[m.end():]
    return content.rstrip() + "\n\n## Sources\n\n" + block + "\n"


def _fetch_text(url: str) -> str:
    import html as _html
    try:
        r = requests.get(url, headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=20)
        if r.status_code != 200:
            return ""
        h = re.sub(r"(?is)<(script|style|noscript|header|footer|nav|aside)[^>]*>.*?</\1>", " ", r.text)
        paras = [re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", p))).strip() for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", h)]
        return "\n".join(p for p in paras if len(p) > 60)[:9000]
    except Exception:
        return ""


_FOREIGN = re.compile(r"\.(?:co\.uk|uk|com\.au|au|co\.nz|nz|ca|ie|in|co\.in|co\.za|za|com\.sg|sg|ph)(?:/|$)|/(?:au|uk|en-gb|en-au|en-ca|ca|nz|in|ie|sg|za|asia|europe)/", re.I)


def _feed_brief(scope_lead: str, scope: str, recent_topics, current_date: str):
    """Free replacement for the web_search radar: Bing News RSS (last week) + the chosen article's own text."""
    import html as _html
    import urllib.parse as _up
    items = []
    try:
        r = requests.get("https://www.bing.com/news/search", params={"q": scope_lead, "format": "rss", "qft": 'interval="8"', "mkt": "en-US", "cc": "US"},
                         headers={"User-Agent": _UA}, timeout=20)
        for it in re.findall(r"<item>(.*?)</item>", r.text, re.S):
            t = _html.unescape((re.search(r"<title>(.*?)</title>", it, re.S) or [None, ""])[1]).strip()
            link = _html.unescape((re.search(r"<link>(.*?)</link>", it, re.S) or [None, ""])[1]).strip()
            u = _up.parse_qs(_up.urlparse(link).query).get("url", [link])[0]
            d = (re.search(r"<pubDate>(.*?)</pubDate>", it) or [None, ""])[1][:16]
            desc = _html.unescape(re.sub(r"<[^>]+>", "", (re.search(r"<description>(.*?)</description>", it, re.S) or [None, ""])[1]))
            if t and u.startswith("http") and "msn.com" not in u and not _FOREIGN.search(u):
                items.append({"title": t, "url": u, "published": d, "desc": desc[:240]})
    except Exception as e:
        print(f"    [topical] feed error: {e}")
    if not items:
        print("    [topical] no feed items")
        return None
    listing = "\n".join(f"[{i}] {x['title']} | source: {_up.urlparse(x['url']).netloc.replace('www.', '')} ({x['published']}): {x['desc'][:160]}" for i, x in enumerate(items[:15]))
    covered = "; ".join(recent_topics) or "none"
    try:
        pick = _llm(_batch=False, model="claude-haiku-5-5", max_tokens=2000, messages=[{"role": "user", "content": (
            f"A U.S. website covers {scope}. Already covered recently: {covered}.\n"
            "From these news items, list the indices of up to 3 that would make the most useful and genuinely relevant article "
            "for this site's readers and are not already covered. Only pick items published by established news organizations, recognized trade publications, government agencies or universities (not blogs, aggregators, press-release mills or unrelated sites); if none qualify, reply NONE. Skip celebrity items, crime blotter, and anything outside the U.S. "
            f"unless clearly relevant to U.S. readers. Reply with only the indices, comma-separated, best first, or NONE.\n\n{listing}")}])
        idxs = [int(n) for n in re.findall(r"\d+", pick.content[0].text if pick.content else "")][:3]
    except Exception as e:
        print(f"    [topical] pick error: {e}")
        return None
    for i in idxs:
        if i >= len(items):
            continue
        x = items[i]
        text = _fetch_text(x["url"])
        if len(text) < 1500:
            print(f"    [topical] no fetchable text: {x['url'][:90]}")
            continue
        try:
            b = _llm(_batch=False, model="claude-haiku-5-5", max_tokens=3000, messages=[{"role": "user", "content": (
                f"Today is {current_date}. From the news article below, write a brief for a U.S. website about {scope}. If the story is about laws, courts, "
                "programs, markets or events outside the United States, output only {{}}. Use ONLY facts "
                'stated in the article. Output ONLY a JSON object: {"title": "concise specific Title Case headline under 70 characters, '
                'no em dashes, no clickbait", "angle": "1-2 sentences: the timely hook and why it matters to this site\'s readers", '
                '"key_facts": ["3-6 concrete facts from the article with numbers, dates, names"], "image_query": "2-4 word concrete photo subject"}'
                f"\n\nARTICLE ({x['title']}, {x['published']}):\n{text}")}])
            brief = _parse_json_block(b.content[0].text if b.content else "")
        except Exception as e:
            print(f"    [topical] brief error: {e}")
            continue
        if brief and brief.get("title") and brief.get("key_facts"):
            brief["sources"] = [{"title": x["title"], "url": x["url"], "published": x["published"]}]
            return brief
    return None


def generate_article(keyword: str, site_config: dict, persona: dict, priority: str, voice_style: str = "", stats_mode: bool = False) -> dict:
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    _now          = datetime.now(timezone.utc)
    _current_date = _now.strftime("%B %Y")
    _current_year = _now.year

    niche         = site_config["niche"]
    affiliate_note = site_config.get("affiliate_note", "")
    site_persona  = SITE_PERSONAS.get(site_config.get("repo", ""), {})
    tone          = site_persona.get("tone", "")
    ymyl          = site_persona.get("ymyl", False)
    references    = get_references_for_niche(niche)
    length_target = LENGTH_TARGETS.get(priority, LENGTH_TARGETS["medium"])

    # Pick 1-2 reference links to weave in naturally
    ref_instruction = ""
    if references:
        picked_refs = random.sample(references, min(2, len(references)))
        ref_links = ", ".join(f'[{name}]({url})' for name, url in picked_refs)
        ref_instruction = (
            f"- Naturally reference 1-2 authoritative sources in the text: {ref_links}. "
            "Do not list them -- weave them into a sentence as supporting evidence."
        )

    ymyl_instruction = ""
    if ymyl:
        ymyl_instruction = (
            "- This is a YMYL (Your Money / Your Life) topic. Be factually accurate, "
            "balanced, and note that professional consultation is always advisable. "
            "Do not make guarantees or quote specific dollar figures as typical outcomes."
        )

    voice_instruction = f"\n## Your writing voice for this article:\n{voice_style}\n" if voice_style else ""

    if True:  # no stats-led mode or charts (no research step to verify figures; YMYL)
        stats_instruction = ""
    elif stats_mode:
        stats_instruction = (
            "**This is a DATA-LED article.** Open with the single most surprising number on the topic. Build it "
            "around 5-10 specific statistics from named sources (government data, industry surveys, academic "
            "studies), each attributed inline where it is used. Include one comparison table AND one chart block. "
            "Interpret every figure: what it means for the reader's decision, never a bare stat dump.\n\n"
            + _CHART_SPEC + "\n"
        )
    else:
        stats_instruction = (
            "If, and only if, the topic naturally involves 3 or more comparable figures, you may include one "
            "chart block:\n\n" + _CHART_SPEC + "\n"
        )

    system_prompt = f"""{tone}

You are writing an article for a {niche} website in the voice of {persona['name']}. Do NOT include a byline, author name, or any "By ..." line anywhere in the article body — the byline is added automatically by the site template.
{voice_instruction}
Length target: {length_target['min']}-{length_target['max']} words ({length_target['label']}).

Temporal context (critical):
- Today is {_current_date}. The current year is {_current_year}.
- Do NOT cite a specific past year (e.g. "in 2024") as if it describes the present. If you mean now, it is {_current_year}.
- Prefer "currently", "today", or "as of this year", or omit the year entirely, rather than pinning a stale year.
- Never reference a year later than {_current_year}.

Writing rules (follow every one):
- Write like a knowledgeable human with opinions, not a neutral summarizer. Where the evidence supports it, take a clear stance and say who it applies to. Readers trust a writer who commits.
- Vary your rhythm hard. Some sentences under 8 words. Occasionally let one run past 30. Fragments are fine. Never write three sentences in a row of roughly the same length, and let some paragraphs be a single sentence. Do not make every section the same length.
- Open differently every time: sometimes the direct answer, a blunt claim, a key threshold or number you are sure of, or a question. Never open with "In today's...", "When it comes to...", "In the world of...", "Imagine...", or a scenario about a person.
- Be specific only with things you are sure are true: real product and program names, official form numbers, thresholds, steps, and where to go. "Call the number on the back of your card and ask for X" beats "contact your provider." Never gesture at unnamed evidence ("studies show", "experts say", "research suggests"); either name the source precisely or state the point plainly as guidance.
- Answer the reader's main question within the first three sentences, then go deeper. No warm-up paragraph.
- Add something the top search results usually lack: a decision rule ("if X, do Y"), a worked calculation with stated assumptions, the exact order of steps with what can go wrong at each, or who should NOT do this and why.
- Never invent personal anecdotes, clients, patients, reader emails, conversations, or events, and never claim the author did, saw, tested, or experienced anything specific. General professional judgment is fine ("a common mistake is...", "most people in this situation..."). If a scenario helps, label it clearly as a hypothetical, starting the paragraph with "**Illustration:**". Make sections practical with concrete, verifiable detail instead (real form names, official deadlines, where to call).
- Never write in the first person (no "I", "I'll be honest", "let me walk you through", "what surprised me", "here's what I tell people"). Any example about a person must be clearly hypothetical and start with "For example, suppose"; never give an example person a name, a city and an outcome as if it happened.
- Only attribute a statistic to a named organization if the Sources section links that organization's specific report. Otherwise state the point without the figure or the name.
- The title and meta description may only use place names, numbers and deadlines that appear in the article body.
- Only name a study, report, survey, rule, or statistic you are confident actually exists, with its correct source. Medicare figures (premiums, deductibles, limits, dates) must be official CMS/Medicare.gov values you are sure of; if unsure, explain the idea and point readers to Medicare.gov instead of stating a number. Never invent figures.
- CURRENT 2026 MEDICARE FIGURES (CMS): Part B premium $202.90/month, Part B deductible $283, Part A deductible $1,736 per benefit period, hospital coinsurance $434/day (days 61-90) and $868/day (lifetime reserve), SNF $217/day (days 21-100), Part A buy-in $311 or $565/month, Part D out-of-pocket cap $2,100 and maximum deductible $615. 2026 IRMAA starts above $109,000 single / $218,000 joint (2024 income); tiers $109k/$137k/$171k/$205k/$500k single with Part B totals $284.10/$405.80/$527.50/$649.20/$689.90. Never present 2024 or 2025 amounts ($185, $257, $1,676, $2,000 cap, $106,000 threshold) as current; label any prior-year figure with its year. Announced for 2027 (CMS, November 17, 2026): Part B premium $209.40, Part B deductible $292, Part A deductible $1,776; use these only when the article is about 2027. Medigap Plans K and L (CMS): 2026 out-of-pocket limits are $8,000 (K) and $4,000 (L); both pay 100% of Part A hospital coinsurance and the extra 365 days; K pays 50% and L pays 75% of the Part A deductible, Part B coinsurance, Part A hospice, SNF coinsurance and the first 3 pints of blood; neither covers the Part B deductible, Part B excess charges or foreign travel.
- Never use em dashes (-- or ---). Use commas, colons, parentheses, or a new sentence.
- Use contractions everywhere (you'll, it's, don't, can't, that's).
- Allow mild informality, the occasional aside, and a rhetorical question now and then. Real people digress a little.
- Acknowledge nuance and uncertainty honestly ("the research here is mixed", "this won't work for everyone") instead of false confidence or robotic both-sidesing.
- Where a common misconception exists, name it and correct it with the reason. Do not manufacture contrarian takes.

NEVER use these words/phrases (dead giveaways of AI writing): {_BANNED_WORDS}. Exception: proper nouns and product names that happen to contain one of these words (an "FHA Streamline refinance") are fine when the subject requires them.

Avoid these structural tells:
- The rule of three in every sentence ("X, Y, and Z"). Sometimes list two things, sometimes five.
- "It's not just X, it's Y" / "It's not about X, it's about Y" constructions.
- Ending the article, or every section, by restating what you just said.
- Perfectly balanced "on one hand / on the other hand" hedging on everything.
- Opening every paragraph with its topic sentence. Sometimes bury the point.
- Turning everything into a bulleted list. Prose is fine; use a list only when it genuinely helps.
- Making every section the exact same tone. Vary: passionate in one section, matter-of-fact in another, skeptical in a third.
- Starting consecutive sentences or paragraphs with the same word, and "Not only X but also Y" constructions.
- Colon-formula headings everywhere ("X: Why It Matters"). Vary heading shapes: a plain statement, a question, sometimes just two or three words.
- Ending every section with a tidy one-line takeaway. Some sections should just stop.
- Puffery and significance inflation: "stands as", "plays a key role", "a testament to", "game-changer", "vibrant", "nestled". Say what the thing does instead.
- Tacked-on "-ing" clauses that editorialize ("..., highlighting the importance of X", "..., underscoring how Y"). End the sentence instead.
- Signpost openers and reveal formulas: "Here's the thing", "Here's the kicker", "Let's break it down", "The reality is", "The catch?", "The answer?", "Spoiler:". Just say it.
- Fake-casual openers: "Honestly,", "Look,", "Trust me,", "Real talk:". Informality should come from word choice, not tics.
- Bold-label bullets ("- **Label:** text") for every list, and bolding phrases in every paragraph. Bold sparingly.
- Hedge stacks ("may potentially", "can often help to") and filler qualifiers. One hedge, where it is true, is enough.
- Never make a number look more precise than its source. Ranges are fine. Keep a cited source's exact figure.
{ymyl_instruction}
{ref_instruction}
{affiliate_note}

Output ONLY the article body in Markdown. Start with a normal paragraph, never a heading, and do not restate or rephrase the title as an opening line. Never use a level-1 "# " heading anywhere in the article; every section heading must be "## " or smaller. The page title is rendered separately from frontmatter, so a "# " heading here creates a duplicate oversized title."""

    user_prompt = f"""Write a thorough, genuinely useful article about: {keyword}

Loose structure (vary it -- do not make every article identical):
- Open without a heading, and vary how you open (see the writing rules).
- Cover the topic across a handful of H2 sections, but vary how many, how long they run, and how you approach each. Some can be a few tight paragraphs; let one go deeper.
- Where it genuinely helps, include a step-by-step walkthrough or a comparison, but do not force a list onto everything.
- When the subject involves costs, numbers, timelines, dosages, or options that differ, present that comparison as a Markdown table (a header row, a separator row of dashes like | --- | --- |, then data rows) instead of burying the figures in prose. A concrete data table with real, specific numbers (price or cost ranges, nutrition or dosage values, side-by-side options, timelines by scenario) is one of the strongest signals of original, useful content. Include one such table whenever the topic genuinely supports it, but never invent a table for a subject that has no natural tabular data.
- {_TAKEAWAYS_SPEC}
- Near the end, add a short FAQ: 4-5 real questions readers actually ask, each as an H3 ending in a question mark, with a direct 1-3 sentence answer. (Keep these -- they power our FAQ feature.)
- Include a "## Sources" section before the FAQ or after the last main section. List 3-5 real, authoritative resources a reader can look up (government agencies, standards bodies, named manufacturer guides, well-known reference organizations). Name the organization and the specific resource. Every entry must be a specific source a reader could find online; never a generic pointer such as \"your local building department\", \"your state agency\", or \"the manufacturer's data sheet for your product\". Never invent a paper title, author, or year; if you only know the organization, name just the organization. Format: "- [Source name]: [brief description]".
- Where it genuinely helps, include one or two worked examples, each starting with "**Example:**", using clearly stated assumptions and arithmetic the reader can check. Never present an example as a real person, reader, client, test, or study.
- Close naturally -- no "Conclusion" or "Summary" heading, and do not restate everything.

{stats_instruction}
**Timing:** Mention dates only where figures change over time (annual limits, rates, deadlines), and then say which year they apply to. Do not add "as of" stamps as decoration.

{_site_tools_note()}
Write with the judgment and practical detail of an experienced practitioner, without claiming personal experiences.

**Voice:** Follow the tone in the voice notes (word choice, attitude, pacing). The voice is a style, not a biography: never invent the author's background, clients, tests, or experiences.
"""

    msg = _llm(
        model=_draft_model(site_config.get("repo", "")),
        max_tokens=4000,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}]
    )
    content = _normalize_faq(msg.content[0].text)

    title_hint = ""
    if stats_mode and False:  # stats track off: figures pulled from bodies produced misleading titles
        _nums = re.findall(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?%?", content)
        _nums = [n for n in dict.fromkeys(_nums) if not re.fullmatch(r"(?:19|20)\d\d", n) and len(n.strip("$%")) > 1][:5]
        if _nums:
            title_hint = ("These real figures appear in the article: " + ", ".join(_nums) +
                          ". Leading the title with one of these exact figures is encouraged when it reads naturally. ")

    # Meta description + subject-accurate hero image query (single call)
    meta = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=240,
        messages=[{"role": "user", "content": (
            f"For an article about: {keyword}\n{title_hint}\n"
            "Output ONLY a JSON object (no preamble, no code fence) with these keys:\n"
            '{"title": "A specific, compelling headline in Title Case, 45-65 characters, that a real person '
            "would actually want to click. Keep the core search topic recognizable for SEO, but make it "
            "concrete and valuable, not a bare restatement of the keyword. Lead with the substance or a "
            "genuine answer where it fits. Never invent a specific statistic, percentage, or dollar "
            "savings figure -- you do not have the article's data yet, so any such number would be "
            "fabricated; a count of items ('5 Options', '3 Signs') is fine since it just describes "
            "the list. No em dashes, no clickbait, no year unless essential. "
            "Never claim or imply that a professional wrote, reviewed, approved, or recommends the article (no 'A Vet\'s Guide', "
            "'Therapist\'s Guide', 'Vet-Approved', 'Doctor-Recommended', 'Expert-Reviewed'). "
            'Example: keyword \'average whiplash settlement\' -> \'Whiplash Settlements: What Insurers Actually Pay\'.", '
            '"description": "<140-155 char SEO meta description, plain text, no quotes>", '
            '"image_query": "<2-4 word concrete photographable subject for the hero photo. Name the specific '
            'animal, object, person, or scene the article is about. If the topic names an animal (cat, dog, '
            'chicken, etc.), the query MUST lead with that exact animal. AVOID abstract words like treatment, '
            'cost, guide, symptoms, tips, fear, recovery, safely.>"}'
        )}]
    )
    _mtext = meta.content[0].text.strip()
    title = ""
    description = ""
    image_query = ""
    try:
        _mj = json.loads(re.search(r"\{.*\}", _mtext, re.S).group(0))
        title = str(_mj.get("title", "")).strip()
        description = str(_mj.get("description", "")).strip()
        image_query = str(_mj.get("image_query", "")).strip()
    except Exception:
        pass
    # Guard the generated title: drop if empty or absurdly long (build_markdown falls back to keyword)
    if len(title) > 85:
        title = ""
    # Fallback description cleanup (preserve old robustness against leaked preambles)
    if not description:
        _raw = re.sub(r"^\s*(here'?s?[^:\n]*:|sure[,!:]\s*|certainly[,!:]?\s*|okay[,!:]?\s*)", "", _mtext, flags=re.I).strip()
        _lines = [l.strip().strip('"').strip("'") for l in _raw.split("\n") if l.strip()]
        _clean = [l for l in _lines if not re.search(r"meta description|character range|^here\b|^sure\b|^certainly\b", l, re.I)]
        description = (_clean[0] if _clean else (_lines[0] if _lines else _raw))
    description = description.strip().strip('"').strip("'")[:160]
    if not image_query:
        image_query = _derive_image_query(keyword)

    title, description = _sanitize_claims(title), _sanitize_claims(description)
    title, description = _ground_meta(title, description, content)
    return {"content": content, "title": title, "description": description, "image_query": image_query}

_BANNED_WORDS = (
    "delve, dive into, navigate, navigating, realm, landscape, tapestry, journey, embark, robust, "
    "leverage, seamless, elevate, unlock, harness, foster, cultivate, crucial, essential, vital, pivotal, "
    "holistic, myriad, plethora, testament, underscore, game-changer, in conclusion, in summary, "
    "it's worth noting, it is important to note, that said, ultimately, at the end of the day, ever-evolving, "
    "when it comes to, rest assured, look no further, the bottom line, first and foremost, moreover, "
    "furthermore, firstly, secondly, in today's fast-paced world, utilize, streamline, empower, boasting, "
    "meticulous, meticulously, notably, subsequently, consequently, additionally, cutting-edge, ecosystem, "
    "synergy, whopping, treasure trove, comprehensive, in a nutshell, needless to say, without further ado, "
    "buckle up, let's unpack, spoiler alert, here's the thing, here's the kicker, let's break it down, "
    "let's dive in, the reality is, truth be told, make no mistake, real talk, trust me, stands as, "
    "a testament to, plays a key role, plays a crucial role, plays a vital role, nestled, vibrant, rich tapestry, "
    "ever-changing, deep dive, experts say, experts agree, studies show, research shows"  # slop-v4
)

_CHART_SPEC = ''  # no generated charts (unverifiable figures on a YMYL site)

# ── CONTENT POST-PROCESSING (deterministic de-slop + chart rendering) ─────────

_CHART_FENCE_RE = re.compile(r"```chart[^\n]*\n(.*?)```", re.S)
_CHART_CSS = (
    '<style>.stat-chart{margin:28px 0;padding:18px 20px;border:1px solid var(--border,#e7e5e4);'
    'border-left:4px solid var(--accent,#4338ca);border-radius:12px;background:var(--surface2,#f8fafc)}'
    '.stat-chart .sc-title{font-weight:700;margin-bottom:12px;color:var(--heading,#1e293b)}'
    '.stat-chart .sc-row{display:flex;align-items:center;gap:10px;margin:7px 0}'
    '.stat-chart .sc-label{flex:0 0 34%;font-size:.85rem;color:var(--muted,#475569);text-align:right;overflow-wrap:anywhere}'
    '.stat-chart .sc-track{flex:1;background:var(--border,#e7e5e4);border-radius:6px;height:14px;overflow:hidden}'
    '.stat-chart .sc-bar{display:block;height:100%;background:var(--accent,#4338ca);border-radius:6px}'
    '.stat-chart .sc-val{flex:0 0 auto;font-size:.82rem;font-weight:600;color:var(--heading,#1e293b);min-width:56px}'
    '.stat-chart .sc-src{margin-top:10px;font-size:.75rem;color:var(--muted,#64748b)}'
    '@media(max-width:560px){.stat-chart .sc-label{flex-basis:42%}}</style>'
)

def _scrub_slop(content: str) -> str:
    content = re.sub(r"(?m)^(\s*(?:[-*]|\d+\.)?\s*\*\*[^*\n]{2,40}?)\*\*[ \t]*\u2014[ \t]*", r"\1:** ", content)
    content = re.sub(r"(?m)^As of [A-Z][a-z]+ \d{4},[ \t]*\n", "", content)
    c = re.sub(r"[ \t]*\u2014[ \t]*", ", ", content)
    c = re.sub(r" ,[ \t]+", ", ", c)
    c = re.sub(r"(?<=\w) -- (?=\w)", ", ", c)
    c = re.sub(r"\n#{2,3}[ \t]*(?:In Conclusion|Conclusion|Final Thoughts|Wrapping Up|The Bottom Line|Summary)[ \t]*\n",
               "\n", c, flags=re.I)
    c = re.sub(r"(^|(?<=[.!?])\s+)[Ii]t(?:'|\u2019)s worth noting that\s+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(^|(?<=[.!?])\s+)[Ii]t is (?:also )?important to note that\s+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(?m)^(?:In conclusion|In summary|Ultimately|At the end of the day),\s+(\w)",
               lambda m: m.group(1).upper(), c)
    c = re.sub(r"(^|(?<=[.!?])[ \t]+)(?:Honestly|Look|Trust me|Truth be told|Make no mistake),[ \t]+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(^|(?<=[.!?])[ \t]+)(?:Here(?:'|\u2019)s the thing|The reality is|Real talk):[ \t]+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(^|(?<=[.!?])[ \t]+)Let(?:'|\u2019)s (?:dive in|break (?:it|this) down)[.!:][ \t]*", r"\1", c, flags=re.M)
    return c

def _render_charts(content: str) -> str:
    made = [0]
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    def one(m):
        try:
            spec = json.loads(m.group(1).strip())
            rows = [(str(r[0]).strip()[:48], float(r[1])) for r in spec.get("data", [])]
        except Exception:
            return ""
        rows = [r for r in rows if r[1] >= 0]
        if not 2 <= len(rows) <= 8:
            return ""
        mx = max(v for _, v in rows)
        if mx <= 0:
            return ""
        title = str(spec.get("title", "")).strip()[:90]
        unit = str(spec.get("unit", "")).strip()[:8]
        source = str(spec.get("source", "")).strip()[:140]
        def fmt(v):
            s = f"{v:,.1f}".rstrip("0").rstrip(".")
            if unit in ("$", "\u00a3", "\u20ac"):
                return unit + s
            if unit == "%":
                return s + "%"
            return s + (" " + unit if unit else "")
        bars = "".join(
            f'<div class="sc-row"><span class="sc-label">{esc(l)}</span>'
            f'<span class="sc-track"><span class="sc-bar" style="width:{max(4, round(v * 100 / mx))}%"></span></span>'
            f'<span class="sc-val">{esc(fmt(v))}</span></div>'
            for l, v in rows)
        src_html = f'<div class="sc-src">Source: {esc(source)}</div>' if source else ""
        made[0] += 1
        css = _CHART_CSS if made[0] == 1 else ""
        head = f'<div class="sc-title">{esc(title)}</div>' if title else ""
        return f'\n{css}<div class="stat-chart">{head}{bars}{src_html}</div>\n'
    return _CHART_FENCE_RE.sub(one, content)

_TAKEAWAYS_SPEC = (
    'Right after your opening (2-3 paragraphs in), include a key-takeaways block in this exact fenced format:\n'
    '```takeaways\n'
    '- <first takeaway>\n'
    '- <second takeaway>\n'
    '- <third takeaway>\n'
    '```\n'
    'Use 3-5 tight, specific takeaways, each under 20 words, that directly answer what the reader came for '
    '(these surface in search snippets). Real numbers beat generalities. Use this fence exactly once.'
)

_TAKEAWAYS_FENCE_RE = re.compile(r"```takeaways[^\n]*\n(.*?)```", re.S)

def _render_takeaways(content: str) -> str:
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    def one(m):
        items = [l.strip()[2:].strip() for l in m.group(1).splitlines() if l.strip().startswith("- ")]
        items = [i for i in items if i][:6]
        if len(items) < 2:
            return ""
        lis = "".join(
            '<li style="margin:5px 0">' + re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(i)) + "</li>"
            for i in items)
        return ('\n<div class="kt" style="margin:26px 0;padding:18px 22px;border:1px solid var(--border,#e7e5e4);'
                'border-left:4px solid var(--accent,#4338ca);border-radius:12px;background:var(--surface2,#f8fafc)">'
                '<div style="font-size:.72rem;font-weight:700;letter-spacing:.09em;text-transform:uppercase;'
                'color:var(--accent,#4338ca);margin-bottom:8px">Key takeaways</div>'
                f'<ul style="margin:0;padding-left:1.15em">{lis}</ul></div>\n')
    return _TAKEAWAYS_FENCE_RE.sub(one, content, count=1)

_LINK_STOP = {"2024", "2025", "2026", "the", "and", "for", "with", "your", "what", "when", "how",
              "why", "guide", "best", "you", "can", "does", "much", "get", "top", "new", "actually", "really", "explained"}

def _inject_internal_links(content: str, published, url_prefix: str = "/", max_links: int = 3) -> str:
    # Anchor must cover >=70% of the target slug's IDF-weighted words (so generic phrases like
    # "homeowners insurance" never point at a narrow page); never in the opening paragraph or Sources.
    import math
    toks_of = {s: [t for t in s.split("-") if t and t not in _LINK_STOP and len(t) > 2] for s in published}
    df = {}
    for ts in toks_of.values():
        for t in set(ts):
            df[t] = df.get(t, 0) + 1
    n = max(len(toks_of), 1)
    idf = {t: math.log(n / c) + 0.1 for t, c in df.items()}
    def tok_re(t):
        return re.escape(t[:-1]) + "s?" if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else re.escape(t) + "s?"
    cands = []
    for slug, toks in toks_of.items():
        total = sum(idf[t] for t in toks)
        if len(toks) < 2 or not total:
            continue
        for size in (5, 4, 3, 2):
            for i in range(len(toks) - size + 1):
                ph = toks[i:i + size]
                cov = sum(idf[t] for t in ph) / total
                if cov >= 0.7:
                    pat = r"(?i)\b(" + r"\s+(?:[a-z]{1,4}\s+)?".join(tok_re(t) for t in ph) + r")\b"
                    cands.append((cov, size, slug, pat))
    cands.sort(key=lambda x: (-x[0], -x[1]))
    lines = content.split("\n")
    used, linked, in_fence, seen_prose, in_refs = set(), 0, False, False, False
    for li, line in enumerate(lines):
        s = line.strip()
        if s.startswith("```"):
            in_fence = not in_fence
            continue
        if re.match(r"#{2,3}\s+(Sources|References|Recommended Resources|Further Reading)\b", s, re.I):
            in_refs = True
        elif s.startswith("## "):
            in_refs = False
        if in_fence or in_refs or not s or s.startswith(("#", "|", ">", "-", "*", "<", "!")):
            continue
        if not seen_prose:
            seen_prose = True
            continue
        if linked >= max_links or "](" in s or "http" in s:
            continue
        for cov, size, slug, pat in cands:
            if slug in used:
                continue
            m = re.search(pat, line)
            if not m:
                continue
            lines[li] = line[:m.start(1)] + f"[{m.group(1)}]({url_prefix}{slug}/)" + line[m.end(1):]
            used.add(slug); linked += 1
            break
    return "\n".join(lines)

# ── MARKDOWN BUILDER ──────────────────────────────────────────────────────────

_FAQ_STRIP_RE = re.compile(
    r'\n#{2,3}[ \t]*(?:FAQs?\b|Frequently Asked|Common Questions|Questions People|Q\s*&\s*A)[^\n]*\n'
    r'[\s\S]*?'
    r'(?=\n#{1,2}[ \t]|\n---\n|\n\*Photo:|\Z)', re.IGNORECASE)

def _strip_faq_body(content):
    """Remove the inline FAQ section (## FAQ + ### Q&A) from the body. Stops at the next
    top-level heading, an hr, the photo credit, or end — so closing prose/credits survive."""
    return _FAQ_STRIP_RE.sub('\n', content, count=1)

def _extract_faqs(body):
    """Extract FAQ Q&A pairs (### Question? + answer) from article body for FAQPage schema."""
    import re as _re
    def _sm(t):
        t = _re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
        t = _re.sub(r"[*_`#>]", "", t)
        return _re.sub(r"\s+", " ", t).strip()
    lines = body.split("\n"); faqs = []; i = 0
    while i < len(lines):
        m = _re.match(r"^###\s+(.+\?)\s*$", lines[i].strip())
        if m:
            q = _sm(m.group(1)); ans = []; i += 1
            while i < len(lines):
                ln = lines[i].strip()
                if _re.match(r"^#{1,6}\s", ln) or ln.startswith("---") or ln.startswith("*Photo:") or ln.startswith("!["):
                    break
                if ln: ans.append(ln)
                i += 1
            a = _sm(" ".join(ans))[:600]
            if q and len(a) > 20:
                faqs.append((q.replace('"', "'"), a.replace("\\", "").replace('"', "'")))
        else:
            i += 1
    return faqs[:6]



# -- Title cap fixes -----------------------------------------------------------
_TITLE_CAP_FIXES = [
    (r'\bRving\b','RVing'),(r'\bRvs\b','RVs'),(r'\bRv\b','RV'),
    (r'\bHvac\b','HVAC'),(r'\bHoa\b','HOA'),(r'\bPvc\b','PVC'),(r'\bPex\b','PEX'),
    (r'\bDiy\b','DIY'),(r'\bApr\b','APR'),(r'\bFha\b','FHA'),(r'\bPiti\b','PITI'),
    (r'\bLtv\b','LTV'),(r'\bDti\b','DTI'),(r'\bLlc\b','LLC'),(r'\bIrs\b','IRS'),
    (r'\bEin\b','EIN'),(r'\bSba\b','SBA'),(r'\bRoi\b','ROI'),
    (r'\bSeo\b','SEO'),(r'\bApi\b','API'),(r'\bGps\b','GPS'),(r'\bAi\b','AI'),
    (r'\bRpg\b','RPG'),(r'\bFps\b','FPS'),(r'\bNpcs\b','NPCs'),(r'\bNpc\b','NPC'),
    (r'\bGdc\b','GDC'),(r'\bPax\b','PAX'),(r'\bSdk\b','SDK'),
    (r'\bUi\b','UI'),(r'\bUx\b','UX'),
    (r'\bPtsd\b','PTSD'),(r'\bOcd\b','OCD'),(r'\bCbt\b','CBT'),
    (r'\bDbt\b','DBT'),(r'\bEmdr\b','EMDR'),(r'\bAdhd\b','ADHD'),
    (r'\bAed\b','AED'),(r'\bCpr\b','CPR'),
    (r'\bUsda\b','USDA'),(r'\bFda\b','FDA'),(r'\bCdc\b','CDC'),
    (r'\bAspca\b','ASPCA'),(r'\bCms\b','CMS'),(r'\bSsa\b','SSA'),
    (r'\bDwi\b','DWI'),(r'\bDui\b','DUI'),
    (r'\bKwh\b','kWh'),(r'\bKw\b','kW'),
    (r'\bFaq\b','FAQ'),(r'\bTv\b','TV'),(r'\bHr\b','HR'),(r'\bPto\b','PTO'),
]
_TITLE_CAP_RX = [(re.compile(p), r) for p, r in _TITLE_CAP_FIXES]

def _fix_title_caps(title):
    for rx, r in _TITLE_CAP_RX:
        title = rx.sub(r, title)
    return title

def build_markdown(
    keyword: str,
    article: dict,
    image: dict | None,
    categories: list,
    tags: list,
    persona: dict,
    ymyl: bool,
    disclaimer: str,
    title_override: str = None,
) -> str:
    slug = keyword_to_slug(keyword)
    _title = _fix_title_caps(title_override) if title_override else _fix_title_caps(keyword.title())
    _title = _title.replace('"', "'")
    date = datetime.now(timezone.utc).isoformat()
    image_url = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', image["url"]) if image else ""

    content = article["content"]

    # Append photo credit
    if image and image.get("credit") and image.get("credit_link"):
        content += f"\n\n*Photo: [{image['credit']}]({image['credit_link']}) via Pexels*"

    # Append YMYL disclaimer
    if ymyl and disclaimer:
        content += f"\n\n---\n\n{disclaimer}"

    frontmatter = f"""---
title: "{_title}"
date: {date}
draft: false
description: "{article['description']}"
image: "{image_url}"
categories: {json.dumps(categories)}
tags: {json.dumps(tags)}
author: "{persona['name']}"
author_slug: "{persona.get('slug', '')}"
author_title: "{persona.get('title', '')}"
author_bio: "{persona['bio']}"
slug: "{slug}"
affiliate_disclosure: {"true" if AMAZON_TRACKING_ID else "false"}
---

"""
    # Inject FAQs (extracted from the article body) into frontmatter for FAQPage schema.
    # Fail-safe: never let FAQ handling break publishing.
    try:
        _faqs = _extract_faqs(content)
        if _faqs:
            _fy = "faqs:\n"
            for _q, _a in _faqs:
                _fy += f'  - q: "{_q}"\n    a: "{_a}"\n'
            frontmatter = frontmatter.replace("\n---\n\n", "\n" + _fy + "---\n\n", 1)
            # Remove the inline FAQ from the body — the styled template FAQ section
            # renders from the `faqs:` frontmatter, so keeping the body copy duplicates it.
            content = _strip_faq_body(content)
    except Exception:
        pass
    result = frontmatter + content
    # Defensive: verify the generated markdown has proper YAML frontmatter.
    # Strategy: extract the YAML section (up to the FIRST \n---\n in file), then
    # check that it doesn't contain body content merged in (Bug A pattern).
    # A naive split on \n---\n is insufficient because article bodies often contain
    # --- horizontal rules, which would satisfy the check even for broken articles.
    _ym = re.match(r'^---\n(.*?)\n---(?:\r?\n|$)', result, re.DOTALL)
    if not _ym:
        raise ValueError(f"build_markdown: missing frontmatter closing '---' delimiter. "
                         f"First 200 chars: {result[:200]!r}")
    _yaml_section = _ym.group(1)
    _bug_a = re.search(r'\n\w+: (?:true|false), ', '\n' + _yaml_section)
    if _bug_a:
        raise ValueError(f"build_markdown: Bug A detected — boolean YAML field followed by body content "
                         f"(missing closing ---). Match: {_bug_a.group()!r}")
    return result

# ── GITHUB COMMIT ─────────────────────────────────────────────────────────────

def commit_to_github(repo: str, filename: str, content: str, message: str) -> bool:
    url = f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/content/posts/{filename}"
    sha = None
    r = requests.get(url, headers=GH_HEADERS)
    if r.status_code == 200:
        sha = r.json()["sha"]
    payload = {
        "message": message,
        "content": base64.b64encode(content.encode()).decode(),
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(url, headers=GH_HEADERS, json=payload, timeout=30)
    return r.status_code in [200, 201]


def selfhost_image(repo: str, url: str) -> str | None:
    """Download a hero image and commit it into the repo's static/img/heroes/, returning
    the local /img/heroes/<name>.jpg path. Keeps images self-hosted instead of hotlinking."""
    if not url or not url.startswith("http"):
        return None
    try:
        ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}
        resp = requests.get(url, headers=ua, timeout=30)
        if resp.status_code != 200 or "image" not in resp.headers.get("content-type", ""):
            return None
        m = re.search(r"/photos/(\d+)/", url)
        name = (m.group(1) if m else hashlib.md5(url.encode()).hexdigest()[:12]) + ".jpg"
        path = f"static/img/heroes/{name}"
        gh_url = f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/{path}"
        if requests.get(gh_url, headers=GH_HEADERS, timeout=15).status_code == 200:
            return f"/img/heroes/{name}"
        payload = {"message": f"Self-host hero image {name}",
                   "content": base64.b64encode(resp.content).decode()}
        pr = requests.put(gh_url, headers=GH_HEADERS, json=payload, timeout=30)
        if pr.status_code in (200, 201):
            return f"/img/heroes/{name}"
    except Exception as e:
        print(f"    Self-host image failed: {e}")
    return None


# ── SITEMAP SUBMISSION ────────────────────────────────────────────────────────

def submit_sitemap(domain: str):
    token = os.environ.get("GOOGLE_ACCESS_TOKEN")
    if not token:
        return
    sitemap_url = f"https://{domain}/sitemap.xml"
    url = f"https://www.googleapis.com/webmasters/v3/sites/https%3A%2F%2F{domain}%2F/sitemaps/{requests.utils.quote(sitemap_url, safe='')}"
    r = requests.put(url, headers={"Authorization": f"Bearer {token}"}, timeout=15)
    print(f"  Sitemap: {'submitted' if r.status_code in [200,204] else 'skipped (' + str(r.status_code) + ')'}")


# ── GSC INDEXING API SUBMISSION ───────────────────────────────────────────────
# Submits newly created article URLs to Google's Indexing API so they begin
# indexing shortly after publication, instead of waiting for the daily backfill.
# NOTE: the Indexing API quota is 200 requests/day PER Google Cloud project, and
# all sites share one project — so this is rate-limit aware: it stops cleanly on
# 429/403 (quota) and lets the daily backfill task pick up anything it skips.

def _indexing_access_token():
    refresh = os.environ.get("GSC_INDEXING_TOKEN", "")
    cid     = os.environ.get("GOOGLE_CLIENT_ID", "")
    csec    = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    if not (refresh and cid and csec):
        return None
    try:
        r = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id":     cid,
            "client_secret": csec,
            "refresh_token": refresh,
            "grant_type":    "refresh_token",
        }, timeout=15)
        if r.status_code == 200:
            return r.json().get("access_token")
        print(f"  Indexing: token exchange failed ({r.status_code})")
    except Exception as e:
        print(f"  Indexing: token error {e}")
    return None


def submit_to_indexing(urls: list):
    """Submit new article URLs to the Google Indexing API (shared 200/day quota)."""
    urls = [u for u in urls if u]
    if not urls:
        return
    token = _indexing_access_token()
    if not token:
        print("  Indexing: skipped (no GSC_INDEXING_TOKEN)")
        return
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    ok = 0
    for u in urls:
        try:
            r = requests.post(
                "https://indexing.googleapis.com/v3/urlNotifications:publish",
                headers=headers, json={"url": u, "type": "URL_UPDATED"}, timeout=15,
            )
            if r.status_code == 200:
                ok += 1
            elif r.status_code in (429, 403) and ("quota" in r.text.lower() or "rateLimit" in r.text):
                print(f"  Indexing: daily quota reached after {ok} URLs (daily task will catch the rest)")
                break
            else:
                print(f"  Indexing: {r.status_code} for {u}")
        except Exception as e:
            print(f"  Indexing: error {e}")
    print(f"  Indexing: submitted {ok}/{len(urls)} new URLs to Google")

# ── KEYWORD LOADER ────────────────────────────────────────────────────────────

def load_keywords(repo: str) -> list:
    """Load keywords.csv from GitHub repo, sorted high > medium > low priority."""
    r = requests.get(
        f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/keywords.csv",
        headers=GH_HEADERS
    )
    if r.status_code != 200:
        return []
    content = base64.b64decode(r.json()["content"]).decode()
    reader = csv.DictReader(io.StringIO(content))
    rows = list(reader)
    # Shuffle first, then STABLE-sort by priority: high-priority still publishes first,
    # but topics are randomized within each tier so a batch doesn't pull a run of
    # consecutive same-category keywords (which clustered same-topic articles by date).
    random.shuffle(rows)
    order = {"demand": -1, "high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda x: order.get(x.get("priority", "low").lower(), 2))
    return rows

# ── MAIN PUBLISHER ────────────────────────────────────────────────────────────

# ── TOPICAL (Track B): trend-aware, web-researched article generation ──────────
NICHE_COMMUNITIES = {
    "keto-living-guide":       {"subs": "r/keto, r/ketorecipes, r/xxketo", "scope": "ketogenic and low-carb diet: nutrition science, recipes, products, health research, weight loss"},
    "solar-home-planner":      {"subs": "r/solar, r/SolarDIY", "scope": "residential solar power: panels, costs, tax credits and incentives, installation, home batteries"},
    "solar-planner-guide":     {"subs": "r/solar, r/SolarDIY", "scope": "home solar planning: system sizing, ROI, net metering, incentive and policy changes"},
    "pet-doctor-guide":        {"subs": "r/AskVet, r/pets, r/dogs, r/cats", "scope": "pet health and veterinary care: symptoms, treatments, nutrition, preventive care, product recalls"},
    "rv-life-guide":           {"subs": "r/RVLiving, r/GoRVing, r/vandwellers", "scope": "RV and motorhome living: travel, maintenance, campgrounds, gear, full-time RV life"},
    "mortgage-advisor-guide":  {"subs": "r/Mortgages, r/FirstTimeHomeBuyer, r/RealEstate", "scope": "mortgages and home financing: rates, loan types, refinancing, first-time buyer programs"},
    "home-insurance-guide":    {"subs": "r/Insurance, r/homeowners", "scope": "homeowners insurance: coverage, claims, premiums, disaster policy, rate and market trends"},
    "small-biz-finance-guide": {"subs": "r/smallbusiness, r/Entrepreneur, r/Bookkeeping", "scope": "small business finance: funding, taxes, accounting, cash flow, LLC and tax-law changes"},
    "seniorstrength":          {"subs": "r/Fitness, r/flexibility", "scope": "strength and fitness for adults over 60: exercise, mobility, balance, injury prevention, healthy aging"},
    "chicken-keeper-guide":    {"subs": "r/BackYardChickens, r/chickens", "scope": "backyard chicken keeping: coops, breeds, egg production, flock health, avian flu and poultry news"},
    "fixitrightway":           {"subs": "r/HomeImprovement, r/DIY, r/Fixit", "scope": "home repair and DIY: tools, materials, projects, costs, when to DIY vs hire a pro"},
    "injury-victim-guide":     {"subs": "r/legaladvice, r/personalinjury", "scope": "personal injury and accident claims: the legal process, settlements, insurance, victim rights (general information, not legal advice)"},
    "medicare-starter":        {"subs": "r/medicare, r/HealthInsurance", "scope": "Medicare: enrollment, plan types, Parts A/B/C/D, costs, annual enrollment and policy changes"},
    "therapy-finder-guide":    {"subs": "r/therapy, r/mentalhealth, r/askatherapist", "scope": "mental health and therapy: modalities like CBT, DBT, and EMDR, finding a therapist, insurance, wellbeing"},
    "gamedevproducer":         {"subs": "r/gamedev, r/IndieDev, r/gamedesign", "scope": "indie and studio game development: production, publishing, funding, engines, releases, layoffs, GDC and industry events"},
}

_TOPICAL_RULES = (
    "Writing rules: natural human voice; vary sentence length hard (some under 8 words, an occasional 30+ one); "
    "NEVER use em dashes (use commas, colons, or a new sentence); use contractions; "
    "be specific with the real numbers, names, and dates from the research; never invent personal anecdotes, clients, or events attributed to the author. "
    "NEVER use these AI-tell words/phrases: " + _BANNED_WORDS + ". "
    "(Proper product names containing one of these words are fine.) "
    "Avoid AI structure tells: 'it's not X, it's Y', signpost openers ('Here's the thing', 'The reality is'), "
    "tacked-on '-ing' clauses that editorialize, puffery ('plays a key role'), and unnamed evidence ('experts say')."
)

def _parse_json_block(text):
    text = re.sub(r'^```(?:json)?\s*', '', text.strip()); text = re.sub(r'\s*```$', '', text)
    s = text.find('{')
    if s == -1:
        return None
    d = 0
    for i in range(s, len(text)):
        if text[i] == '{':
            d += 1
        elif text[i] == '}':
            d -= 1
            if d == 0:
                try:
                    return json.loads(text[s:i+1])
                except Exception:
                    return None
    return None

def _intent_dup(candidate: str, existing) -> str:
    """Existing slug that already covers the candidate's reader question or news story, else ''."""
    existing = sorted(set(existing))
    if not existing or not candidate:
        return ''
    try:
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        msg = client.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=150,
            messages=[{"role": "user", "content": (
                "Existing articles on a website (URL slugs, one per line):\n" + "\n".join(existing) +
                f"\n\nProposed new article: \"{candidate}\"\n\n"
                "Would the proposed article mainly answer the same reader question, or cover the same news story or law change, "
                "as one existing article, so readers and search engines would see the two pages as duplicates?\n"
                "- Reworded titles, a different year, or a 'what it means now' follow-up on the same story ARE duplicates.\n"
                "- A narrower page is NOT a duplicate when it has its own distinct question (a specific injury, state, product, "
                "or situation versus a general guide).\n"
                'Reply with only JSON: {"duplicate": true or false, "slug": "matching existing slug or empty"}')}])
        d = _parse_json_block(msg.content[0].text) or {}
        s = str(d.get("slug", "")).strip().strip("/")
        return s if d.get("duplicate") and s in existing else ''
    except Exception as e:
        print(f"    [dedup] intent check skipped ({e})")
        return ''


def generate_topical_article(site_config: dict, persona: dict, voice_style: str = "", recent_topics=None):
    """Discover a current topic via web search, research it, and write a timely article.
    Returns dict(keyword, content, description, image_query, category) or None on any failure."""
    repo = site_config.get("repo", "")
    comm = NICHE_COMMUNITIES.get(repo)
    if not comm:
        return None
    recent_topics = recent_topics or []
    sp = SITE_PERSONAS.get(repo, {})
    tone = sp.get("tone", "")
    ymyl = sp.get("ymyl", False)
    now = datetime.now(timezone.utc)
    current_date = now.strftime("%B %Y")
    current_year = now.year
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    scope_lead = comm["scope"].split(":")[0]
    recent_blurb = ("; ".join(recent_topics)) or "none yet"

    radar_prompt = f"""You are a content strategist for a website about {comm['scope']}.
Today is {current_date}.

Find ONE genuinely CURRENT, topical angle for a new article: something tied to recent news, a fresh trend, a new release/product/policy, a seasonal moment, or an active community discussion happening RIGHT NOW ({current_date}). It must NOT be a generic evergreen how-to. It should feel timely and worth reading this month.

Search the web for {scope_lead} news and developments from the last 1 to 3 months. Also weigh what people are actively discussing in communities like {comm['subs']}.

Do NOT pick anything close to these already-covered topics: {recent_blurb}.

When done researching, output ONLY a JSON object (no prose before or after):
{{
  "title": "A concise specific Title Case headline UNDER 70 characters. No em dashes. No clickbait. Omit year unless essential.",
  "angle": "1-2 sentences: the timely hook and why it matters now",
  "key_facts": ["3-6 concrete CURRENT facts with specifics: numbers, dates, names"],
  "sources": [{{"title": "source name", "url": "https://...", "published": "approx date"}}],
  "image_query": "2-4 word hero photo search query"
}}"""

    brief = _feed_brief(scope_lead, comm["scope"], recent_topics, current_date)
    if not brief or not brief.get("title") or not brief.get("key_facts"):
        print("    [topical] no usable brief; skipping")
        return None

    title = _fix_title_caps(re.sub(r"[ \t]*—[ \t]*", ", ", brief["title"]).strip())

    # Deterministic same-story guard: the radar sometimes re-picks a story already
    # covered under a reworded title (the prompt-side "do NOT pick" list is advisory
    # only). Token-overlap against recent topics is the hard stop.
    _TSTOP = {"the", "and", "for", "what", "now", "new", "you", "your", "how", "why",
              "with", "that", "this", "are", "just", "into", "from", "2025", "2026"}
    def _ttoks(s):
        return {w for w in re.sub(r"[^a-z0-9 ]", " ", str(s).lower()).split()
                if len(w) > 2 and w not in _TSTOP}
    _new = _ttoks(title)
    for _prev in recent_topics:
        _old = _ttoks(_prev)
        if _new and _old and len(_new & _old) / len(_new | _old) >= 0.45:
            print(f"    [topical] near-duplicate of existing '{str(_prev)[:60]}'; skipping")
            return None
    _dup = _intent_dup(f"{title}. {brief.get('angle', '')}", [str(t).replace(' ', '-') for t in recent_topics])
    if _dup:
        print(f"    [topical] same story as existing /{_dup}/; skipping")
        return None
    facts = "\n".join(f"- {f}" for f in brief.get("key_facts", []))
    srcs = brief.get("sources", []) or []
    src_lines = "\n".join(f"- {s.get('title','source')} | {s.get('url','')} | {s.get('published','')}" for s in srcs)
    ymyl_note = ("\n- This is a YMYL topic. Be accurate and balanced and note that professional consultation is advisable. Do not give guarantees or specific personal advice.") if ymyl else ""
    voice_note = f"\nYour writing voice: {voice_style}\n" if voice_style else ""

    system = f"""{tone}

You are writing a TIMELY, topical article (not an evergreen how-to). Today is {current_date}. The current year is {current_year}. Never reference a year later than {current_year}.
{voice_note}
- Never write in the first person (no "I", "I'll be honest", "let me walk you through", "what surprised me", "here's what I tell people"). Any example about a person must be clearly hypothetical and start with "For example, suppose"; never give an example person a name, a city and an outcome as if it happened.
- Only attribute a statistic to a named organization if the Sources section links that organization's specific report. Otherwise state the point without the figure or the name.
- The title and meta description may only use place names, numbers and deadlines that appear in the article body.
Length target: 900-1400 words.

{_TOPICAL_RULES}{ymyl_note}

Output ONLY the article body in Markdown. Start with a normal paragraph, never a heading. Never use a level-1 "# " heading anywhere; all section headings must be "## " or smaller (the title comes from frontmatter and is rendered separately, so a "# " here creates a duplicate oversized title)."""

    user = f"""Write a current, topical article.

TITLE: {title}
TIMELY ANGLE: {brief.get('angle','')}

CURRENT RESEARCH (real and current, ground every claim in these, invent nothing):
{facts}

SOURCES (cite only these; weave them inline as evidence, then list them in a Sources section):
{src_lines}

Structure:
1. Open with the timely hook: what's happening now and why the reader should care. No heading.
2. 3-5 H2 sections of analysis and practical takeaways. Explainer/analysis, NOT a numbered how-to. Where the research above includes figures, costs, or side-by-side options, present one of them as a Markdown table (header row, a | --- | --- | separator, then data rows) rather than only prose. If the research includes 3 or more comparable figures, you may also include one chart block.
{_CHART_SPEC}
3. Cite the source(s) above inline naturally; never add a source that is not listed. {_TAKEAWAYS_SPEC}
4. A short closing paragraph (no heading).
5. A final section titled exactly "## Sources" listing every source as: - [title](url) (published date).
{_site_tools_note()}"""

    try:
        wmsg = _llm(
            model=WRITER_MODEL, max_tokens=4000, system=system,
            messages=[{"role": "user", "content": user}],
        )
    except Exception as e:
        print(f"    [topical] write error: {e}")
        return None

    article_md = "".join(getattr(b, "text", "") for b in wmsg.content if getattr(b, "type", "") == "text")
    article_md = re.sub(r"[ \t]*—[ \t]*", ", ", article_md).strip()
    if len(article_md) < 600:
        print("    [topical] write too short; skipping")
        return None

    try:
        dmsg = client.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=80,
            messages=[{"role": "user", "content": f"Write a 140-155 character SEO meta description for an article titled '{title}'. Plain text, no quotes."}],
        )
        description = dmsg.content[0].text.strip().replace('"', "'")[:160]
    except Exception:
        description = (brief.get("angle", "") or title)[:155]

    title, description = _sanitize_claims(title), _sanitize_claims(description)
    title, description = _ground_meta(title, description, article_md)
    print(f"    [topical] ok: {title}")
    return {"keyword": title, "content": article_md, "description": description,
            "image_query": brief.get("image_query") or title, "category": "trending", "sources": srcs}



_ROLE_RX = r"(?:Vet Tech|Vet|Veterinarian|Doctor|Physician|Nurse|Therapist|Psychologist|Lawyer|Attorney|CPA|Accountant|Adjuster|Underwriter|Electrician|Plumber|Contractor|Trainer|Dietitian|Nutritionist|Mechanic|Expert)"

def _sanitize_claims(s: str) -> str:
    """Strip implied professional authorship/review/approval from titles and meta descriptions."""
    if not s:
        return s
    s = re.sub(rf"\b(?:A|An|The)\s+{_ROLE_RX}(?:'s|s')\s+", "A ", s, flags=re.I)
    s = re.sub(rf"\b(?:A|An|The)\s+{_ROLE_RX}\s+(Guide|Handbook|Checklist|Playbook|Breakdown)\b", r"A \1", s, flags=re.I)
    s = re.sub(rf"\b{_ROLE_RX}[- ](?:Approved|Recommended|Reviewed|Backed|Tested|Vetted)\b\s*", "", s, flags=re.I)
    s = re.sub(rf"\s*\b(?:approved|recommended|reviewed|vetted) by (?:a |an |our )?{_ROLE_RX}s?\b", "", s, flags=re.I)
    return re.sub(r"\s{2,}", " ", s).strip(" ,:")

def _site_tools_note() -> str:
    """The site's own free tools, so articles can link the proprietary layer where it genuinely helps."""
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "tools.json")
        tools = [t for t in json.load(open(p, encoding="utf-8")) if t.get("url") and t.get("label")]
    except Exception:
        return ""
    if not tools:
        return ""
    lines = "\n".join(f"- [{t['label']}]({t['url']}): {t.get('desc', '')}".rstrip(": ") for t in tools[:12])
    return ("\nThis site has its own free tools. If one directly helps the reader with this topic, link to it once, "
            "in context, with a descriptive anchor. Never force it and never link more than one:\n" + lines + "\n")

_PERSONA_RX = re.compile(
    r"(?im)\b(?:after|in|over|with|during) (?:my |nearly |almost |more than |over )?(?:\d+|a decade|two decades|ten|fifteen|twenty)\+? years "
    r"(?:of|as|in|working|practicing|treating|handling|helping|coaching|training|doing|running|keeping|raising|installing|inspecting|reviewing|underwriting|adjusting)"
    r"|\bin (?:my|our) (?:clinic|practice|exam room|shop)\b|\bmy (?:patients|clients|practice|clinic|caseload|customers)\b"
    r"|\bas an? (?:former |licensed |certified |practicing )?(?:vet|veterinarian|vet tech|physician|doctor|nurse|therapist|psychologist|counselor|dietitian|trainer|CPA|accountant|electrician|plumber|contractor|inspector|adjuster|underwriter|loan officer|attorney|lawyer|installer|mechanic)\b(?=[^.\n]{0,60}\b(?:I|I've|I'd|I'm|my|me)\b)"
    r"|\b(?:I'm an?|I am an?|I was an?|I worked as an?|I spent \d+ years as an?) (?:former |licensed |certified |practicing )?"
    r"(?:vet|veterinarian|vet tech|physician|doctor|nurse|therapist|psychologist|counselor|dietitian|trainer|CPA|accountant|electrician|plumber|contractor|inspector|adjuster|underwriter|loan officer|attorney|lawyer|installer|mechanic)\b"
    r"|\bI(?:'ve| have)? (?:seen|treated|worked with|handled|helped|coached|trained|inspected|installed|underwritten|adjusted|counseled) (?:hundreds|thousands|dozens|countless|so many)\b"
    r"|\bin my (?:experience|career|practice)\b|\bearly in my career\b|^\s*\**Scenario\b")


# fresh-audit gates (2026-12-20)
_VOICE_RX = re.compile(
    r"\b(?:I'll be (?:honest|straight|blunt|frank|direct)|I will be honest|[Ll]et me (?:tell|be honest|be clear|explain|walk|give you)|[Ww]hat surprised me|I want you to|[Hh]ere's what I|I've (?:seen|watched|talked|spoken|worked|helped|heard)|I (?:always|usually|often) (?:tell|recommend|advise)|[Ii]n my (?:experience|years|work)|than I expected)\b"
    r"|\b(?:[Aa]|[Oo]ne|[Aa]nother) (?:\d+-year-old |[A-Z][a-z]+ )?(?:reader|client|homeowner|driver|patient|owner|family|couple|retiree|woman|man|veteran|policyholder|claimant|keeper|borrower|buyer|founder|developer)\b[^.\n]{0,60}\b(?:in|from|near) [A-Z][a-z]+(?![^.\n]*(?:hypothetical|for example|suppose|imagine))"
    r"|\b[Rr]eal (?:scenario|example|case story)\b|\breader named\b")

def _voice_hit(content: str) -> bool:
    for m in _VOICE_RX.finditer(content):
        s0 = max(content.rfind(".", 0, m.start()), content.rfind("\n", 0, m.start())) + 1
        if not re.search(r"(?i)hypothetical|for example|for instance|suppose|imagine|say you", content[s0:m.end() + 120]):
            return True
    return False


_ORG_RX = re.compile(r"(?:Institute|Association|Council|Bureau|Department|Administration|University|Journal|Research|CDC|NHTSA|IIHS|Verisk|IBHS|NAIC|FEMA|NerdWallet|Bankrate|J\.D\. Power|Consumer Reports|Gallup|Pew|RAND|Harvard|Stanford|Mayo Clinic|AVMA|AAHA|ASPCA|CMS|IRS|SBA|CFPB|NREL|SEIA)")
_STATVERB_RX = re.compile(r"\b(?:according to|data from|reports? that|found that|shows? that|survey|study|studies|analysis)\b", re.I)
_SENSITIVE_RX = re.compile(r"(?i)depress|antidepress|suicid|self-harm|anxiety|panic|ptsd|trauma|grief|mental health|psychiatr|bipolar|eating disorder|addiction|overdose|cancer|chemo|dementia|seizure|poison|toxic|emergency")


def _stat_gate(content: str, niche: str) -> str:
    """Gate: statistics credited to a named organization without a link to that organization get the figure and attribution removed. Fails open."""
    linked = " ".join(re.findall(r"\[[^\]]*\]\(([^)]+)\)", content)).lower() + " " + " ".join(re.findall(r"\[([^\]]*)\]\(", content)).lower()
    hits = []
    for sent in re.split(r"(?<=[.!?])\s+", content):
        if "](" in sent or not re.search(r"\d", sent) or not _STATVERB_RX.search(sent):
            continue
        orgs = _ORG_RX.findall(sent)
        if orgs and not any(o.lower().replace(".", "") in linked.replace(".", "") for o in orgs):
            hits.append(sent.strip())
    if not hits:
        return content
    try:
        prompt = (f"These sentences from a {niche} article credit a statistic to a named organization, but the article does not link that organization's report. "
                  "For each, return a rewrite that keeps the practical point but removes the specific figure and the organization's name, or \"\" to delete it if nothing useful remains. "
                  "Do not add new facts. No em dashes. Return ONLY a JSON array of {\"find\": <sentence copied exactly>, \"replace\": <rewrite>}.\n\n" + "\n".join(f"- {h}" for h in hits[:15]))
        msg = _llm(model=WRITER_MODEL, max_tokens=2000, messages=[{"role": "user", "content": prompt}])
        m = re.search(r"\[.*\]", msg.content[0].text, re.S)
        edits = json.loads(m.group(0)) if m else []
        applied = 0
        for e in edits[:15]:
            f, r = e.get("find", ""), e.get("replace", "")
            if f and isinstance(r, str) and content.count(f) == 1:
                content = content.replace(f, r)
                applied += 1
        print(f"    Stat gate: {applied}/{len(hits)} unlinked attributed stats fixed")
    except Exception as ex:
        print(f"    Stat gate skipped: {ex}")
    return content


_US_STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming")


def _ground_meta(title: str, description: str, content: str):
    """Title and description may only use states and figures that appear in the body."""
    body = content.lower()
    for st in re.findall(_US_STATES, title or ""):
        if st.lower() not in body:
            title = re.sub(rf"\s*(?:in|for) {st}\b", "", title).strip(" :,-")
    bad = [n for n in re.findall(r"\d[\d,.]*%?", description or "") if n.rstrip(".,") not in content]
    if bad:
        parts = [s for s in re.split(r"(?<=[.!?])\s+", description) if not any(b in s for b in bad)]
        if parts:
            description = " ".join(parts)
    return title, description


def _dedupe_sentences(content: str) -> str:
    def fix(par):
        ss = re.split(r"(?<=[.!?])\s+", par)
        out = []
        for s in ss:
            k = re.sub(r"\W+", " ", s).strip().lower()
            if out and len(k) > 25:
                pk = re.sub(r"\W+", " ", out[-1]).strip().lower()
                if k in pk or pk in k:
                    if len(k) > len(pk):
                        out[-1] = s
                    continue
            out.append(s)
        return " ".join(out)
    return "\n".join(fix(l) if l and not l.lstrip().startswith(("#", "|", "-", "*", "<", "{{")) else l for l in content.split("\n"))

def _depersona(content: str, niche: str) -> str:
    """Gate: if first-person professional experience survived the fact-check, rewrite only those sentences. Fails open."""
    if not _PERSONA_RX.search(content) and not _voice_hit(content):
        return content
    try:
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        prompt = (
            f"This {niche} article is published under a pen name with no professional license or career history. Return ONLY a JSON array of "
            "edits, each {\"find\": <one complete sentence copied exactly>, \"replace\": <rewritten complete sentence, or \"\" to delete>}. "
            "Edit only sentences that use first-person voice (such as 'I'll be honest', 'let me walk you through', 'I always tell people', 'what surprised me'), that describe an example person in a named place as if it really happened, or where the writer claims personal professional experience, credentials, clients, patients, cases, "
            "or a personal story, and case studies about specific named readers, clients, or pets. Rewrite them as general guidance "
            "with the same practical meaning, or as a clearly hypothetical example starting 'For example,'. Every replace must be a "
            "complete grammatical sentence. Keep facts, numbers, and markdown unchanged. No em dashes. Return [] if nothing qualifies.\n\nARTICLE:\n" + content)
        msg = _llm(model=WRITER_MODEL, max_tokens=3000, messages=[{"role": "user", "content": prompt}])
        m = re.search(r"\[.*\]", msg.content[0].text, re.S)
        edits = json.loads(m.group(0)) if m else []
        applied = 0
        for e in edits[:20]:
            f, r = e.get("find", ""), e.get("replace", "")
            if f and isinstance(r, str) and content.count(f) == 1:
                content = content.replace(f, r)
                applied += 1
        print(f"    De-persona: {applied}/{len(edits)} edits applied")
    except Exception as ex:
        print(f"    De-persona skipped: {ex}")
    return content


SITE_CURRENT_FACTS = 'CURRENT 2026 MEDICARE FIGURES (CMS): Part B premium $202.90/month, Part B deductible $283, Part A deductible $1,736 per benefit period, hospital coinsurance $434/day (days 61-90) and $868/day (lifetime reserve), SNF $217/day (days 21-100), Part A buy-in $311 or $565/month, Part D out-of-pocket cap $2,100 and maximum deductible $615. 2026 IRMAA starts above $109,000 single / $218,000 joint (2024 income); tiers $109k/$137k/$171k/$205k/$500k single with Part B totals $284.10/$405.80/$527.50/$649.20/$689.90. Never present 2024 or 2025 amounts ($185, $257, $1,676, $2,000 cap, $106,000 threshold) as current; label any prior-year figure with its year. Announced for 2027 (CMS, November 17, 2026): Part B premium $209.40, Part B deductible $292, Part A deductible $1,776; use these only when the article is about 2027. Medigap Plans K and L (CMS): 2026 out-of-pocket limits are $8,000 (K) and $4,000 (L); both pay 100% of Part A hospital coinsurance and the extra 365 days; K pays 50% and L pays 75% of the Part A deductible, Part B coinsurance, Part A hospice, SNF coinsurance and the first 3 pints of blood; neither covers the Part B deductible, Part B excess charges or foreign travel.'


def _fact_check(content: str, niche: str) -> str:
    """Second pass: correct or soften unverifiable claims before publishing. Fails open."""
    try:
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        prompt = (
            f"You are a strict fact-checker for a {niche} website. Review the article below and return ONLY a JSON "
            "array of edits, each {\"find\": <exact substring copied verbatim from the article>, \"replace\": <corrected text>}. "
            "Edit only: (1) invented personal anecdotes or claims the author did, saw, or experienced something "
            "(rewrite as general guidance or a sentence starting 'For example,'); (2) statistics, prices, dates, limits, "
            "or official figures you are not confident are correct (correct them if you are sure; otherwise cut the claim or rewrite the sentence around something concrete you are sure of, "
            "never substituting vague filler like 'a significant amount' or 'depending on many factors', and never stacking hedges); (3) studies, reports, books, products, or companies that are misattributed or that "
            "you are not confident exist (fix the attribution or remove the reference); (4) clearly wrong facts. "
            "Each find must be ONE complete sentence copied exactly, and each replace must be the complete rewritten sentence that "
            "reads correctly in context (never a fragment), or \"\" to delete a sentence that says nothing once the claim is removed. Check who makes or owns every named product or company. "
            "Do not change style, headings, or anything correct. "
            "Use no em dashes. Return [] if nothing needs fixing. At most 15 edits.\n\n" + SITE_CURRENT_FACTS + " Treat any statement that contradicts these facts as wrong and fix it.\n\nARTICLE:\n" + content
        )
        msg = _llm(model=WRITER_MODEL, max_tokens=3000,
                                     messages=[{"role": "user", "content": prompt}])
        raw = msg.content[0].text
        m = re.search(r"\[.*\]", raw, re.S)
        edits = json.loads(m.group(0)) if m else []
        applied = 0
        for e in edits[:15]:
            f, r = e.get("find", ""), e.get("replace", "")
            if f and isinstance(r, str) and content.count(f) == 1:
                content = content.replace(f, r)
                applied += 1
        print(f"    Fact-check: {applied}/{len(edits)} edits applied")
    except Exception as ex:
        print(f"    Fact-check skipped: {ex}")
    return content

def publish_site(site_name: str, count: int):
    if site_name not in SITES:
        print(f"Site '{site_name}' not in SITES_CONFIG")
        return

    site = SITES[site_name]
    repo = site["repo"]
    niche = site["niche"]
    print(f"\nPublishing {count} articles to {site_name} ({site['domain']})")

    # Load keywords + already-published slugs
    keywords       = load_keywords(repo)
    published      = get_published_slugs(repo)
    ymyl           = SITE_PERSONAS.get(repo, {}).get("ymyl", False)
    disclaimer     = SITE_PERSONAS.get(repo, {}).get("disclaimer", "")
    # Round-robin offset: continues rotation from where previous publish runs left off
    voice_offset   = len(published)

    if not keywords:
        print(f"  No keywords found")
        return

    # Skip already-published keywords
    unpublished = [
        kw for kw in keywords
        if keyword_to_slug(kw.get("keyword", "")) not in published
    ]

    # Skip NEAR-duplicate keywords (slug-token Jaccard >= 0.8 vs any published slug).
    # Prevents the same topic publishing twice under a different slug (a "low value" trigger).
    _pub_tok = [_slug_tokens(s) for s in published]
    def _near_dup(kw):
        t = _slug_tokens(keyword_to_slug(kw.get("keyword", "")))
        if not t:
            return False
        for pt in _pub_tok:
            if pt and len(t & pt) / len(t | pt) >= 0.8:
                return True
        return False
    _before = len(unpublished)
    unpublished = [kw for kw in unpublished if not _near_dup(kw)]
    if len(unpublished) < _before:
        print(f"  Skipped {_before - len(unpublished)} near-duplicate keyword(s)")

    if not unpublished:
        print(f"  All keywords already published!")
        return

    # Intent-duplicate guard: skip keywords whose reader question an existing article already answers
    to_publish, _pool, _checks = [], set(published), 0
    for _kw in unpublished:
        if len(to_publish) >= count or _checks >= count + 10:
            break
        _checks += 1
        _m = _intent_dup(_kw.get("keyword", ""), _pool)
        if _m:
            print(f"  Skipped '{_kw.get('keyword', '')}': same intent as existing /{_m}/")
            continue
        to_publish.append(_kw)
        _pool.add(keyword_to_slug(_kw.get("keyword", "")))
    if not to_publish:
        print("  No non-duplicate keywords left in this batch")
        return
    used_img_ids = get_used_image_ids(repo)
    if used_img_ids:
        print(f"  Pre-seeded {len(used_img_ids)} existing image IDs for dedup")
    new_urls     = []   # URLs of articles created this run, for Indexing API submission

    # Load site-specific authors for round-robin persona selection
    _af = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'authors.json')
    _site_authors = json.load(open(_af, encoding='utf-8')) if os.path.exists(_af) else []

    for i, kw_row in enumerate(to_publish, 1):
        keyword  = kw_row.get("keyword", "")
        category = kw_row.get("category", niche)
        priority = kw_row.get("priority", "medium").lower()
        # Round-robin through portfolio voices; offset by published count so rotation
        # continues correctly across daily runs (article 201 picks up where 200 left off)
        voice    = PORTFOLIO_VOICES[(voice_offset + i - 1) % len(PORTFOLIO_VOICES)]
        if _site_authors:
            persona = _site_authors[(voice_offset + i - 1) % len(_site_authors)]
            # no cross-site contributor voice layered on the site author
            voice = {"name": persona["name"], "bio": persona.get("bio", ""),
                     "style": "Write in a clear, warm, practical voice. Do not invent personal anecdotes."}
        else:
            persona  = {"name": voice["name"], "bio": voice["bio"]}

        # ── Track rotation (round-robin): topical / stats-led / evergreen ──
        _slot = (voice_offset + i) % 3
        stats_mode = _slot == 1
        topical = None
        if _slot == 0:
            try:
                _recent = [s.replace('-', ' ') for s in published]
                topical = generate_topical_article(site, persona, voice_style=voice["style"], recent_topics=_recent)
                if topical and keyword_to_slug(topical["keyword"]) in published:
                    print("    Topical topic already covered; using evergreen")
                    topical = None
            except Exception as _te:
                print(f"    Topical generation failed ({_te}); falling back to evergreen")
                topical = None

        if topical:
            keyword   = topical["keyword"]
            category  = topical.get("category", "trending")
            img_query = topical.get("image_query") or keyword
            print(f"\n  [{i}/{count}] TOPICAL: {keyword} (author: {persona['name']})")
        else:
            img_query = None  # set after generation, from the article's own image_query
            _mode = "STATS: " if stats_mode else ""
            print(f"\n  [{i}/{count}] {_mode}{keyword} (priority: {priority}, author: {persona['name']})")

        try:
            check_api_budget()

            if topical:
                article = {"content": topical["content"], "description": topical["description"]}
            else:
                # Generate article with portfolio voice style
                article = generate_article(keyword, site, persona, priority, voice_style=voice["style"], stats_mode=stats_mode)
            print(f"    Article: {len(article['content'])} chars")
            article["content"] = _fact_check(article["content"], niche)
            article["content"] = _depersona(article["content"], niche)
            if topical and topical.get("sources"):
                article["content"] = _ensure_sources(article["content"], topical["sources"])

            try:
                article["content"] = enrich.link_sources(article["content"], keyword, ANTHROPIC_API_KEY)
            except Exception as _se:
                print(f"    Sources linking skipped ({_se})")
            article["content"] = _stat_gate(article["content"], niche)

            # Evergreen: use the article's subject-accurate image query (set post-generation)
            if not topical and not img_query:
                img_query = article.get("image_query") or _derive_image_query(keyword)

            # Takeaways + charts render, internal links, affiliate injection, de-slop LAST
            _prefix = "/posts/" if "gamedev" in repo else "/"
            article["content"] = _render_takeaways(article["content"])
            article["content"] = _render_charts(article["content"])
            article["content"] = _inject_internal_links(article["content"], published, _prefix)
            article["content"] = _dedupe_sentences(_scrub_slop(article["content"]))
            _blocks = None
            try:
                article["content"], _blocks = enrich.add_blocks(article["content"], keyword if topical else (article.get("title") or keyword), repo, ANTHROPIC_API_KEY, model=(enrich.BLOCK_MODEL if ymyl else enrich.FAST_MODEL))
            except Exception as _be:
                print(f"    Blocks skipped ({_be})")

            # Fetch image
            image = fetch_image(img_query, used_img_ids)
            if image and image.get("url", "").startswith("http"):
                local = selfhost_image(repo, image["url"])
                if local:
                    image["url"] = local
            print(f"    Image: {'ok' if image else 'none'}")

            # Build markdown
            tags = _pick_tags(article.get("title") or keyword, article.get("description", ""))
            markdown = build_markdown(
                keyword, article, image,
                categories=[category],
                tags=tags,
                persona=persona,
                ymyl=ymyl,
                disclaimer=disclaimer,
                title_override=(keyword if topical else (article.get("title") or None)),
            )

            # Commit
            markdown  = normalize_amazon_tags(markdown)
            filename  = keyword_to_slug(keyword) + ".md"
            committed = False
            if _blocks:
                try:
                    committed = enrich.commit_files(GITHUB_ORG, repo, {f"content/posts/{filename}": markdown, f"data/blocks/{filename[:-3]}.json": json.dumps(_blocks, indent=1, ensure_ascii=False) + "\n"}, f"Add: {keyword}", GITHUB_TOKEN)
                except Exception as _ce:
                    print(f"    Blocks commit failed ({_ce})")
            if not committed:
                committed = commit_to_github(repo, filename, markdown, f"Add: {keyword}")
            print(f"    Commit: {'ok' if committed else 'FAILED'}")
            if committed:
                new_urls.append(f"https://{site['domain']}{_prefix}{keyword_to_slug(keyword)}/")

            # Organic delay between articles
            delay = random.randint(45, 90)
            print(f"    Waiting {delay}s...")
            time.sleep(delay)

        except Exception as e:
            print(f"    Error: {e}")
            continue

    submit_sitemap(site["domain"])
    submit_to_indexing(new_urls)
    print(f"\nDone: {site_name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--site",  required=True, help="Site name or 'all'")
    parser.add_argument("--count", type=int, default=2, help="Articles per site (default: 2)")
    args = parser.parse_args()

    print(f"Content Publisher | {datetime.now().strftime('%Y-%m-%d %H:%M UTC')}")
    check_api_budget()

    if args.site == "all":
        for site_name in SITES:
            publish_site(site_name, args.count)
    else:
        publish_site(args.site, args.count)

    print("\nPublishing complete.")


if __name__ == "__main__":
    main()
