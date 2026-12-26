/** Suggested merges in the redaction review: plain logic, tested with node --test. */

export interface SuggestionSide {
  name: string;
  placeholder: string;
  /** A sentence of the documents the name appears in. */
  sentence: string;
}

/** Two redacted names that may be the same person or company. */
export interface MergeSuggestion {
  id: string;
  status: "likely" | "check";
  kind: string;
  from: SuggestionSide;
  /** The name that stays when they are merged. */
  into: SuggestionSide;
}

export interface Suggestions {
  suggestions: MergeSuggestion[];
  /** Pairs of names that were not compared (out of time, or the local model stopped). */
  suggestionsUnchecked: number;
}

export function suggestionLabel(status: MergeSuggestion["status"]): string {
  return status === "likely" ? "Likely the same" : "Check this one";
}

/** The suggestions the filter box keeps: by name or placeholder, as in the list below them. */
export function filterSuggestions(list: MergeSuggestion[], filter: string): MergeSuggestion[] {
  const f = filter.trim().toLowerCase();
  if (!f) return list;
  return list.filter((s) =>
    [s.from, s.into].some((x) => x.name.toLowerCase().includes(f) || x.placeholder.toLowerCase().includes(f))
  );
}

/** The review as cached, with the suggestions left after "Not the same". Its id does not change. */
export function withSuggestions<T extends object>(review: T | undefined, left: Suggestions): (T & Suggestions) | undefined {
  return review && { ...review, suggestions: left.suggestions, suggestionsUnchecked: left.suggestionsUnchecked };
}

export function suggestionCount(n: number): string {
  return `${n} suggested merge${n === 1 ? "" : "s"}`;
}
