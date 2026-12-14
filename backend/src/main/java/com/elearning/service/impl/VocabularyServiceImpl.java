package com.elearning.service.impl;

import com.elearning.common.ErrorCode;
import com.elearning.dto.request.CreateVocabularyRequest;
import com.elearning.dto.request.UpdateVocabularyRequest;
import com.elearning.dto.request.VocabularySearchCriteria;
import com.elearning.dto.response.VocabularyDetailResponse;
import com.elearning.dto.response.VocabularyDuplicateCheckResponse;
import com.elearning.dto.response.VocabularyResponse;
import com.elearning.entity.Radical;
import com.elearning.entity.Vocabulary;
import com.elearning.exception.BusinessException;
import com.elearning.repository.RadicalRepository;
import com.elearning.repository.VocabularyRepository;
import com.elearning.service.VocabularyService;
import com.elearning.specification.VocabularySpecification;
import com.elearning.common.AuditActionType;
import com.elearning.common.AuditResourceType;
import com.elearning.service.ManagementAuditService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;
import org.springframework.data.jpa.domain.Specification;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.text.Normalizer;
import java.util.HashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Implementation of {@link VocabularyService}.
 * Read-only transaction at class level guarantees transactional safety.
 * Handles dynamic search via JPA {@link Specification}, Admin CRUD operations,
 * and encapsulates Entities to DTOs.
 */
@Service
@Transactional(readOnly = true)
public class VocabularyServiceImpl implements VocabularyService {

    private static final Pattern HANZI_CJK_PATTERN = Pattern.compile("^[\\p{IsHan}]+$");

    private final VocabularyRepository vocabularyRepository;
    private final RadicalRepository radicalRepository;
    private final com.elearning.repository.LessonVocabularyRepository lessonVocabularyRepository;
    private final com.elearning.repository.PersonalNoteRepository personalNoteRepository;
    private final com.elearning.repository.CardProgressRepository cardProgressRepository;
    private final com.elearning.repository.ReviewLogRepository reviewLogRepository;
    private final ManagementAuditService managementAuditService;

    @Autowired
    public VocabularyServiceImpl(VocabularyRepository vocabularyRepository,
                                 RadicalRepository radicalRepository,
                                 com.elearning.repository.LessonVocabularyRepository lessonVocabularyRepository,
                                 com.elearning.repository.PersonalNoteRepository personalNoteRepository,
                                 com.elearning.repository.CardProgressRepository cardProgressRepository,
                                 com.elearning.repository.ReviewLogRepository reviewLogRepository,
                                 ManagementAuditService managementAuditService) {
        this.vocabularyRepository = vocabularyRepository;
        this.radicalRepository = radicalRepository;
        this.lessonVocabularyRepository = lessonVocabularyRepository;
        this.personalNoteRepository = personalNoteRepository;
        this.cardProgressRepository = cardProgressRepository;
        this.reviewLogRepository = reviewLogRepository;
        this.managementAuditService = managementAuditService;
    }

    public VocabularyServiceImpl(VocabularyRepository vocabularyRepository,
                                 RadicalRepository radicalRepository,
                                 com.elearning.repository.LessonVocabularyRepository lessonVocabularyRepository,
                                 com.elearning.repository.PersonalNoteRepository personalNoteRepository,
                                 com.elearning.repository.CardProgressRepository cardProgressRepository,
                                 com.elearning.repository.ReviewLogRepository reviewLogRepository) {
        this(vocabularyRepository, radicalRepository, lessonVocabularyRepository, personalNoteRepository, cardProgressRepository, reviewLogRepository, null);
    }

    @Override
    public Page<VocabularyResponse> getAllVocabularies(Pageable pageable) {
        Pageable effectivePageable = resolveEffectivePageable(pageable);
        return vocabularyRepository.findAll(effectivePageable)
                .map(VocabularyResponse::fromEntity);
    }

    @Override
    public Page<VocabularyResponse> searchVocabularies(VocabularySearchCriteria criteria, Pageable pageable) {
        if (criteria == null || criteria.isEmpty()) {
            return getAllVocabularies(pageable);
        }

        Pageable effectivePageable = resolveEffectivePageable(pageable);
        Specification<Vocabulary> spec = VocabularySpecification.fromCriteria(criteria);

        return vocabularyRepository.findAll(spec, effectivePageable)
                .map(VocabularyResponse::fromEntity);
    }

    @Override
    public VocabularyDetailResponse getVocabularyById(Long vocabId) {
        if (vocabId == null) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "ID từ vựng không được để trống");
        }

        Vocabulary vocabulary = vocabularyRepository.findById(vocabId)
                .orElseThrow(() -> new BusinessException(ErrorCode.NOT_FOUND, "Không tìm thấy từ vựng với ID: " + vocabId));

        return VocabularyDetailResponse.fromEntity(vocabulary);
    }

    @Override
    @Transactional
    public VocabularyDetailResponse createVocabulary(CreateVocabularyRequest request) {
        if (request == null) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "Yêu cầu tạo từ vựng không được để trống");
        }

        String hanzi = normalizeText(request.getHanzi());
        validateHanzi(hanzi);

        String pinyin = normalizeText(request.getPinyin());
        String rawPinyin = request.getPinyinRaw() != null && !request.getPinyinRaw().isBlank()
                ? ExcelParserServiceImpl.toPinyinRaw(request.getPinyinRaw())
                : ExcelParserServiceImpl.toPinyinRaw(pinyin);
        String meaningHanViet = normalizeText(request.getMeaningHanViet());

        findDuplicateByCompositeKey(hanzi, pinyin, rawPinyin, meaningHanViet, null)
                .ifPresent(existing -> {
                    throw new BusinessException(ErrorCode.CONFLICT,
                            buildDuplicateMessage(hanzi, pinyin, rawPinyin, meaningHanViet));
                });

        Vocabulary vocabulary = new Vocabulary();
        vocabulary.setHanzi(hanzi);
        vocabulary.setPinyin(pinyin);
        vocabulary.setPinyinRaw(rawPinyin);
        vocabulary.setMeaningHanViet(meaningHanViet);
        vocabulary.setMeaningVi(request.getMeaningVi() != null ? request.getMeaningVi().trim() : "");
        vocabulary.setAudioUrl(request.getAudioUrl());
        vocabulary.setVideoWritingUrl(request.getVideoWritingUrl());
        vocabulary.setExampleSentence(request.getExampleSentence());
        vocabulary.setExampleTranslation(request.getExampleTranslation());
        vocabulary.setHskLevel(request.getHskLevel());

        if (request.getRadicalIds() != null && !request.getRadicalIds().isEmpty()) {
            for (Integer radicalId : request.getRadicalIds()) {
                Radical radical = radicalRepository.findById(radicalId)
                        .orElseThrow(() -> new BusinessException(ErrorCode.NOT_FOUND,
                                "Không tìm thấy bộ thủ với ID: " + radicalId));
                vocabulary.addRadical(radical);
            }
        }

        Vocabulary saved = vocabularyRepository.save(vocabulary);
        VocabularyDetailResponse response = VocabularyDetailResponse.fromEntity(saved);

        if (managementAuditService != null) {
            String details = String.format("Thêm từ vựng mới: %s (%s)", saved.getHanzi(), saved.getPinyin());
            managementAuditService.logSuccess(
                    AuditActionType.VOCABULARY_CREATE,
                    AuditResourceType.VOCABULARY,
                    String.valueOf(saved.getVocabId()),
                    details,
                    null,
                    response
            );
        }

        return response;
    }

    @Override
    @Transactional
    public VocabularyDetailResponse updateVocabulary(Long vocabId, UpdateVocabularyRequest request) {
        if (vocabId == null) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "ID từ vựng không được để trống");
        }
        if (request == null) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "Yêu cầu cập nhật từ vựng không được để trống");
        }

        Vocabulary vocabulary = vocabularyRepository.findByIdWithLock(vocabId)
                .orElseThrow(() -> new BusinessException(ErrorCode.NOT_FOUND, "Không tìm thấy từ vựng với ID: " + vocabId));

        VocabularyDetailResponse beforeSnapshot = VocabularyDetailResponse.fromEntity(vocabulary);

        String hanzi = normalizeText(request.getHanzi());
        validateHanzi(hanzi);

        String pinyin = normalizeText(request.getPinyin());
        String rawPinyin = request.getPinyinRaw() != null && !request.getPinyinRaw().isBlank()
                ? ExcelParserServiceImpl.toPinyinRaw(request.getPinyinRaw())
                : ExcelParserServiceImpl.toPinyinRaw(pinyin);
        String meaningHanViet = normalizeText(request.getMeaningHanViet());

        findDuplicateByCompositeKey(hanzi, pinyin, rawPinyin, meaningHanViet, vocabId)
                .ifPresent(existing -> {
                    throw new BusinessException(ErrorCode.CONFLICT,
                            buildDuplicateMessage(hanzi, pinyin, rawPinyin, meaningHanViet));
                });

        vocabulary.setHanzi(hanzi);
        vocabulary.setPinyin(pinyin);
        vocabulary.setPinyinRaw(rawPinyin);
        vocabulary.setMeaningHanViet(meaningHanViet);
        vocabulary.setMeaningVi(request.getMeaningVi() != null ? request.getMeaningVi().trim() : "");
        vocabulary.setAudioUrl(request.getAudioUrl());
        vocabulary.setVideoWritingUrl(request.getVideoWritingUrl());
        vocabulary.setExampleSentence(request.getExampleSentence());
        vocabulary.setExampleTranslation(request.getExampleTranslation());
        vocabulary.setHskLevel(request.getHskLevel());

        // Update radical relationships: clear current and re-add
        Set<Radical> currentRadicals = new HashSet<>(vocabulary.getRadicals());
        for (Radical r : currentRadicals) {
            vocabulary.removeRadical(r);
        }

        if (request.getRadicalIds() != null && !request.getRadicalIds().isEmpty()) {
            for (Integer radicalId : request.getRadicalIds()) {
                Radical radical = radicalRepository.findById(radicalId)
                        .orElseThrow(() -> new BusinessException(ErrorCode.NOT_FOUND,
                                "Không tìm thấy bộ thủ với ID: " + radicalId));
                vocabulary.addRadical(radical);
            }
        }

        Vocabulary updated = vocabularyRepository.save(vocabulary);
        VocabularyDetailResponse response = VocabularyDetailResponse.fromEntity(updated);

        if (managementAuditService != null) {
            String details = String.format("Cập nhật từ vựng #%d: %s (%s)", updated.getVocabId(), updated.getHanzi(), updated.getPinyin());
            managementAuditService.logSuccess(
                    AuditActionType.VOCABULARY_UPDATE,
                    AuditResourceType.VOCABULARY,
                    String.valueOf(updated.getVocabId()),
                    details,
                    beforeSnapshot,
                    response
            );
        }

        return response;
    }

    @Override
    @Transactional
    public void deleteVocabulary(Long vocabId) {
        if (vocabId == null) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "ID từ vựng không được để trống");
        }

        Vocabulary vocabulary = vocabularyRepository.findByIdWithLock(vocabId)
                .orElseThrow(() -> new BusinessException(ErrorCode.NOT_FOUND, "Không tìm thấy từ vựng với ID: " + vocabId));

        VocabularyDetailResponse beforeSnapshot = VocabularyDetailResponse.fromEntity(vocabulary);

        // 1. Guard against breaking Curriculum / Lesson relationships (R3.1)
        if (lessonVocabularyRepository != null && lessonVocabularyRepository.existsByVocabulary_VocabId(vocabId)) {
            throw new BusinessException(ErrorCode.CONFLICT,
                    "Không thể xóa từ vựng đang được liên kết với bài học");
        }

        // 2. Guard against destroying learner personal notes (R3.1)
        if (personalNoteRepository != null && personalNoteRepository.existsByVocabulary_VocabId(vocabId)) {
            throw new BusinessException(ErrorCode.CONFLICT,
                    "Không thể xóa từ vựng đang có ghi chú cá nhân của người học");
        }

        // 3. Guard against orphaning mutable SRS CardProgress (R3.1)
        if (cardProgressRepository != null && cardProgressRepository.existsByItemTypeAndItemId("VOCABULARY", vocabId)) {
            throw new BusinessException(ErrorCode.CONFLICT,
                    "Không thể xóa từ vựng đang có tiến trình học tập (CardProgress) của người học");
        }

        // 4. Guard against orphaning immutable SRS ReviewLog history (R3.1)
        if (reviewLogRepository != null && reviewLogRepository.existsByItemTypeAndItemId("VOCABULARY", vocabId)) {
            throw new BusinessException(ErrorCode.CONFLICT,
                    "Không thể xóa từ vựng đã có lịch sử ôn tập (ReviewLog) trong hệ thống");
        }

        try {
            vocabularyRepository.delete(vocabulary);
            vocabularyRepository.flush();

            if (managementAuditService != null) {
                String details = String.format("Xóa từ vựng #%d: %s (%s)", vocabId, vocabulary.getHanzi(), vocabulary.getPinyin());
                managementAuditService.logSuccess(
                        AuditActionType.VOCABULARY_DELETE,
                        AuditResourceType.VOCABULARY,
                        String.valueOf(vocabId),
                        details,
                        beforeSnapshot,
                        null
                );
            }
        } catch (DataIntegrityViolationException ex) {
            throw new BusinessException(ErrorCode.CONFLICT,
                    "Không thể xóa từ vựng đang được liên kết với bài học hoặc dữ liệu khác trong hệ thống");
        }
    }

    @Override
    public VocabularyDuplicateCheckResponse checkDuplicateVocabulary(String hanzi, String pinyin, String pinyinRaw,
                                                                     String meaningHanViet, Long excludeVocabId) {
        String normHanzi = normalizeText(hanzi);
        String normPinyin = normalizeText(pinyin);
        String normRawPinyin = (pinyinRaw != null && !pinyinRaw.isBlank())
                ? ExcelParserServiceImpl.toPinyinRaw(pinyinRaw)
                : ExcelParserServiceImpl.toPinyinRaw(normPinyin);
        String normHanViet = normalizeText(meaningHanViet);

        if (normHanzi.isEmpty() || normPinyin.isEmpty() || normRawPinyin.isEmpty() || normHanViet.isEmpty()) {
            return VocabularyDuplicateCheckResponse.notDuplicate();
        }
        if (!HANZI_CJK_PATTERN.matcher(normHanzi).matches()) {
            return VocabularyDuplicateCheckResponse.notDuplicate();
        }

        return findDuplicateByCompositeKey(normHanzi, normPinyin, normRawPinyin, normHanViet, excludeVocabId)
                .map(existing -> VocabularyDuplicateCheckResponse.duplicateOf(
                        existing.getVocabId(),
                        buildDuplicateMessage(normHanzi, normPinyin, normRawPinyin, normHanViet)))
                .orElseGet(VocabularyDuplicateCheckResponse::notDuplicate);
    }

    private String normalizeText(String value) {
        if (value == null) {
            return "";
        }
        return Normalizer.normalize(value.trim(), Normalizer.Form.NFC);
    }

    private void validateHanzi(String hanzi) {
        if (hanzi == null || hanzi.isBlank()) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "Chữ Hán không được để trống");
        }
        if (hanzi.length() > 50) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR, "Chữ Hán không được vượt quá 50 ký tự");
        }
        if (!HANZI_CJK_PATTERN.matcher(hanzi).matches()) {
            throw new BusinessException(ErrorCode.VALIDATION_ERROR,
                    "Chữ Hán chứa ký tự không hợp lệ, bắt buộc phải là chữ Hán chuẩn");
        }
    }

    private Optional<Vocabulary> findDuplicateByCompositeKey(String hanzi, String pinyin, String rawPinyin,
                                                             String meaningHanViet, Long excludeVocabId) {
        List<Vocabulary> candidates = vocabularyRepository.findAllByHanziAndPinyinRaw(hanzi, rawPinyin);
        if (candidates == null || candidates.isEmpty()) {
            return Optional.empty();
        }
        for (Vocabulary existing : candidates) {
            if (existing == null) {
                continue;
            }
            if (excludeVocabId != null && excludeVocabId.equals(existing.getVocabId())) {
                continue;
            }
            String existingHanzi = normalizeText(existing.getHanzi());
            String existingPinyin = normalizeText(existing.getPinyin());
            String existingPinyinRaw = ExcelParserServiceImpl.toPinyinRaw(existing.getPinyinRaw());
            String existingHanViet = normalizeText(existing.getMeaningHanViet());

            if (existingHanzi.equals(hanzi)
                    && existingPinyin.equalsIgnoreCase(pinyin)
                    && existingPinyinRaw.equals(rawPinyin)
                    && existingHanViet.equalsIgnoreCase(meaningHanViet)) {
                return Optional.of(existing);
            }
        }
        return Optional.empty();
    }

    private String buildDuplicateMessage(String hanzi, String pinyin, String rawPinyin, String meaningHanViet) {
        return "Từ vựng trùng lặp: đã tồn tại bản ghi có cùng Chữ Hán '" + hanzi +
                "', Pinyin '" + pinyin + "', Pinyin không dấu '" + rawPinyin +
                "' và Nghĩa Hán-Việt '" + meaningHanViet + "'";
    }

    private Pageable resolveEffectivePageable(Pageable pageable) {
        if (pageable == null) {
            return PageRequest.of(0, 20, Sort.by("vocabId").ascending());
        }
        if (pageable.getSort().isUnsorted()) {
            return PageRequest.of(pageable.getPageNumber(), pageable.getPageSize(), Sort.by("vocabId").ascending());
        }
        return pageable;
    }
}
