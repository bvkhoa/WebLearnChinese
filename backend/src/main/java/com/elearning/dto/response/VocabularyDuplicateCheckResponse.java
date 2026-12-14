package com.elearning.dto.response;

/**
 * Response DTO for admin real-time vocabulary duplicate check.
 * Checks composite uniqueness across hanzi, pinyin (accented), pinyinRaw (toneless), and meaningHanViet.
 */
public class VocabularyDuplicateCheckResponse {

    private boolean duplicate;
    private Long existingVocabId;
    private String message;

    public VocabularyDuplicateCheckResponse() {
    }

    public VocabularyDuplicateCheckResponse(boolean duplicate, Long existingVocabId, String message) {
        this.duplicate = duplicate;
        this.existingVocabId = existingVocabId;
        this.message = message;
    }

    public static VocabularyDuplicateCheckResponse notDuplicate() {
        return new VocabularyDuplicateCheckResponse(false, null, null);
    }

    public static VocabularyDuplicateCheckResponse duplicateOf(Long existingVocabId, String message) {
        return new VocabularyDuplicateCheckResponse(true, existingVocabId, message);
    }

    public boolean isDuplicate() {
        return duplicate;
    }

    public void setDuplicate(boolean duplicate) {
        this.duplicate = duplicate;
    }

    public Long getExistingVocabId() {
        return existingVocabId;
    }

    public void setExistingVocabId(Long existingVocabId) {
        this.existingVocabId = existingVocabId;
    }

    public String getMessage() {
        return message;
    }

    public void setMessage(String message) {
        this.message = message;
    }
}
