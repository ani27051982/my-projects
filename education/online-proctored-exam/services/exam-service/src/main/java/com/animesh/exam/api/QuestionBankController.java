// Author: Animesh Kumar Dubey
package com.animesh.exam.api;

import com.animesh.exam.api.ExamController.QuestionRequest;
import com.animesh.exam.api.ExamController.QuestionResponse;
import com.animesh.exam.domain.QuestionBankDocument;
import com.animesh.exam.domain.QuestionBankService;
import com.animesh.exam.support.Caller;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.time.Instant;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/v1/question-banks")
public class QuestionBankController {
    private final QuestionBankService banks;

    public QuestionBankController(QuestionBankService banks) { this.banks = banks; }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public BankResponse create(Caller caller, @Valid @RequestBody BankRequest request) {
        caller.requireInstructor();
        return BankResponse.from(banks.create(caller.tenantId(), request.name(), request.description(),
                request.questions().stream().map(QuestionRequest::toQuestion).toList()));
    }

    @GetMapping
    public List<BankSummary> list(Caller caller) {
        caller.requireInstructor();
        return banks.list(caller.tenantId()).stream().map(BankSummary::from).toList();
    }

    @GetMapping("/{bankId}")
    public BankResponse get(Caller caller, @PathVariable String bankId) {
        caller.requireInstructor();
        return BankResponse.from(banks.get(bankId, caller.tenantId()));
    }

    @PutMapping("/{bankId}")
    public BankResponse replace(Caller caller, @PathVariable String bankId, @Valid @RequestBody ReplaceBankRequest request) {
        caller.requireInstructor();
        return BankResponse.from(banks.replace(bankId, caller.tenantId(), request.version(), request.name(),
                request.description(), request.questions().stream().map(QuestionRequest::toQuestion).toList()));
    }

    /** Published exams keep their copies. A draft that draws from the bank can't be published any more. */
    @DeleteMapping("/{bankId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(Caller caller, @PathVariable String bankId) {
        caller.requireInstructor();
        banks.delete(bankId, caller.tenantId());
    }

    public record BankRequest(@NotBlank @Size(max = 200) String name, @Size(max = 2000) String description,
            @NotEmpty @Size(max = 500) List<@Valid @NotNull QuestionRequest> questions) { }

    public record ReplaceBankRequest(@NotNull @Min(1) Integer version, @NotBlank @Size(max = 200) String name,
            @Size(max = 2000) String description, @NotEmpty @Size(max = 500) List<@Valid @NotNull QuestionRequest> questions) { }

    /** points is null when the questions are worth different points; such a bank can't be drawn from. */
    public record BankSummary(String bankId, String name, String description, int questionCount, Integer points, int version,
            Instant updatedAt) {
        static BankSummary from(QuestionBankDocument bank) {
            List<Integer> points = bank.getQuestions().stream().map(question -> question.points()).distinct().toList();
            return new BankSummary(bank.getId(), bank.getName(), bank.getDescription(), bank.getQuestions().size(),
                    points.size() == 1 ? points.get(0) : null, bank.getVersion(), bank.getUpdatedAt());
        }
    }

    public record BankResponse(String bankId, String name, String description, List<QuestionResponse> questions, int version,
            Instant updatedAt) {
        static BankResponse from(QuestionBankDocument bank) {
            return new BankResponse(bank.getId(), bank.getName(), bank.getDescription(),
                    bank.getQuestions().stream().map(QuestionResponse::from).toList(), bank.getVersion(), bank.getUpdatedAt());
        }
    }
}
