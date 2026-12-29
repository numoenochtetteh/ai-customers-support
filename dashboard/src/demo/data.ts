import type { Message, SupportEvent, Ticket } from "../lib/types.ts"

// Hand-authored fictional conversations grounded in knowledge_base/*.md.
// These are illustrative support responses, not recorded Gemini output.
const support = "support@example.com"
const signoff = "\n\nHarbor & Pine support"
type Conversation = {
  name: string
  email: string
  subject: string
  category: string
  status: string
  proposed_action?: string
  turns: string[]
}

const conversations: Conversation[] = [
  {
    name: "Maya Brooks", email: "maya.brooks@example.com",
    subject: "Which paddleboard suits a 90 kg beginner?", category: "paddle-boards", status: "answered",
    turns: [
      "Hello, I'm Maya. I weigh 90 kg and will carry a small dry bag. I'm new to paddleboarding and plan to use it on calm water. Would the 10'6\" or 11' board suit me better?",
      "Hi Maya,\n\nThe 11' All-round would be the better fit. It supports riders up to 110 kg including gear and is our most stable board.\n\nThe 10'6\" All-round is rated for up to 85 kg including gear, so it would be too small for the weight you described. If you fall between sizes, choose the larger board." + signoff,
    ],
  },
  {
    name: "Leo Chen", email: "leo.chen@example.com",
    subject: "Missing screws in my HP-S3 bookcase", category: "shelving", status: "escalated", proposed_action: "ship-hardware-kit",
    turns: [
      "Hi, I'm Leo. My HP-S3 bookcase arrived in walnut, but the bag seems to be missing several screws. Can you help me work out which hardware I need?",
      "Hi Leo,\n\nThe HP-S3 uses hardware kit HK-S, which includes the cam locks, dowels, screws and wall anchor. Could you send your order number so a colleague can review the missing hardware?\n\nThank you for confirming the model." + signoff,
      "Thanks. My order reference is DEMO-1002. The model on the box is HP-S3, and it is the screws that are missing.",
      "Hi Leo,\n\nThank you for sending the details. We have received your message about the missing screws, and a colleague will reply within one business day." + signoff,
    ],
  },
  {
    name: "Nora Patel", email: "nora.patel@example.com",
    subject: "How do I start a return through Amazon?", category: "returns-and-warranty", status: "answered",
    turns: [
      "Hello, I'm Nora. I bought a Harbor & Pine garden lamp through Amazon 12 days ago. Where do I start a return?",
      "Hi Nora,\n\nYou can start a return in Your Orders on Amazon within 30 days of delivery. Amazon provides the return label and handles the return process.\n\nAll our orders go through Amazon, so returns are arranged there too. We cannot start or approve a return from our side." + signoff,
    ],
  },
  {
    name: "Owen Reed", email: "owen.reed@example.com",
    subject: "Warranty coverage for the board and accessories", category: "returns-and-warranty", status: "answered",
    turns: [
      "Hi, I'm Owen. Before I buy a paddleboard, could you explain the warranty on the board and pump? Does it cover accidental punctures?",
      "Hi Owen,\n\nThe board, seams and valve have a two-year warranty. The paddle, pump, fin and leash have a one-year warranty.\n\nThe warranty covers manufacturing faults. It does not cover damage from use, such as a puncture caused by a rock." + signoff,
    ],
  },
  {
    name: "Ava Morgan", email: "ava.morgan@example.com",
    subject: "I'd like a person to review my refund request", category: "returns-and-warranty", status: "escalated",
    turns: [
      "Hello, I'm Ava. I'm disappointed with the shelving I ordered and would like a refund. Could a person review this with me?",
      "Hi Ava,\n\nThank you for getting in touch. We have received your refund request, and a colleague will reply within one business day." + signoff,
    ],
  },
  {
    name: "Elias Turner", email: "elias.turner@example.com",
    subject: "Typical delivery time for replacement parts", category: "shipping", status: "answered",
    turns: [
      "Hi, I'm Elias. What is the usual shipping time for replacement parts, and is there a delivery charge? Do they come with tracking?",
      "Hi Elias,\n\nReplacement parts and kits ship from our warehouse free of charge. The usual process is for them to leave within two business days and arrive in three to seven business days.\n\nA tracking link is emailed when the parcel leaves. Replacement parts go to the same address as the original order; a colleague handles any shipment arrangements." + signoff,
    ],
  },
  {
    name: "Iris Bennett", email: "iris.bennett@example.com",
    subject: "My shelving delivery has not arrived", category: "shipping", status: "escalated",
    turns: [
      "Hello, I'm Iris. My shelving was expected yesterday, but the parcel hasn't arrived. My order reference is DEMO-1007. Could someone check what happened?",
      "Hi Iris,\n\nThank you for letting us know about the delayed parcel. We have received your message, and a colleague will reply within one business day." + signoff,
    ],
  },
  {
    name: "Finn Wallace", email: "finn.wallace@example.com",
    subject: "Which hardware kit does my cube unit use?", category: "shelving", status: "answered",
    turns: [
      "Hi, I'm Finn. My cube unit is missing some cam locks. I haven't found the model code yet. Where should I look, and what information do you need?",
      "Hi Finn,\n\nYou can find the model code on the assembly manual or the box label. Our cube units use hardware kit HK-C, which contains the cam locks, dowels, screws and wall anchor.\n\nPlease send the model code and your order number so a colleague can review the missing components." + signoff,
    ],
  },
]

export function createFixtures() {
  const tickets: Ticket[] = []
  const messages: Record<number, Message[]> = {}
  const events: SupportEvent[] = []
  conversations.forEach((conversation, index) => {
    const id = 101 + index
    const base = Date.UTC(2026, 11, 28, 14, 40 - index * 5)
    messages[id] = conversation.turns.map((body, turn) => ({
      id: id * 10 + turn,
      direction: turn % 2 === 0 ? "in" : "out",
      from_address: turn % 2 === 0 ? conversation.email : support,
      body,
      created_at: new Date(base + turn * 60_000).toISOString(),
    }))
    tickets.push({
      id,
      subject: conversation.subject,
      customer_email: conversation.email,
      category: conversation.category,
      status: conversation.status,
      proposed_action: conversation.proposed_action ?? null,
      updated_at: messages[id].at(-1)!.created_at,
    })
    events.push({
      id: 210 - index,
      gmail_message_id: `demo-inbound-${id}`,
      status: "processed",
      attempts: 1,
      error: null,
      created_at: messages[id][0].created_at,
    })
  })
  events.push(
    { id: 202, gmail_message_id: "demo-quota-stop", status: "failed", attempts: 3,
      error: "Model retry limit reached; human review required.", created_at: "2026-12-28T13:40:00Z" },
    { id: 201, gmail_message_id: "demo-send-review", status: "failed", attempts: 1,
      error: "Ambiguous send outcome; human review required.", created_at: "2026-12-28T13:35:00Z" },
    { id: 200, gmail_message_id: "demo-automatic-mail", status: "skipped", attempts: 1,
      error: null, created_at: "2026-12-28T13:30:00Z" },
  )
  return { tickets, messages, events }
}
