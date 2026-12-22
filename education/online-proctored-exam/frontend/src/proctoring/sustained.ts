// Author: Animesh Kumar Dubey

/** Counts time only once something has lasted long enough, then counts it from its start. */
export class Sustained {
  private streak = 0;

  constructor(private readonly minimumSeconds: number) {}

  /** Returns the seconds to add for this step. */
  update(happening: boolean, seconds: number): number {
    if (!happening) {
      this.streak = 0;
      return 0;
    }
    const before = this.streak;
    this.streak += seconds;
    if (this.streak <= this.minimumSeconds) return 0;
    return before <= this.minimumSeconds ? this.streak : seconds;
  }
}
