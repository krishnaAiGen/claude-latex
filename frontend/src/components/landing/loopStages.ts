/**
 * The four stages of the autonomous research loop, shared by the hero ring and
 * the thesis section so the story is told from one source.
 *
 * Every stage pairs what the agents do with the critic that argues back, because
 * the loop only closes if each step is challenged before the next one starts.
 */
export type LoopStage = {
  n: string;
  /** Full name, used in prose. */
  name: string;
  /** Short form for the ring labels, where horizontal room is scarce. */
  short: string;
  /** What the agents do at this step. */
  lead: string;
  /** What the critic sends back before the loop moves on. */
  critic: string;
};

export const LOOP_STAGES: LoopStage[] = [
  {
    n: "01",
    name: "Research",
    short: "Research",
    lead: "Agents read the field and index what matters.",
    critic: "Every claim is traced back to its source.",
  },
  {
    n: "02",
    name: "Experiment",
    short: "Experiment",
    lead: "Agents design the study, write the code, and run it.",
    critic: "Results are re-run on fresh seeds before they count.",
  },
  {
    n: "03",
    name: "Write paper",
    short: "Write",
    lead: "Agents draft in LaTeX with citations that resolve.",
    critic: "Every number is checked against the run behind it.",
  },
  {
    n: "04",
    name: "Review",
    short: "Review",
    lead: "Agents grade the draft against the target venue.",
    critic: "What is still weak becomes the next question.",
  },
];
