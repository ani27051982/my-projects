// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

/** Safe errors for enforcing two-person control and one decision per case. */
class MakerCheckerConflictException extends RuntimeException { }

class ApprovalConflictException extends RuntimeException { }

class ApprovalDetailsMissingException extends RuntimeException { }

/** The approver did not name the newest finished investigation, so they may not have seen it. */
class EvidenceNotSeenException extends RuntimeException { }
