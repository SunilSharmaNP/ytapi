<?php
declare(strict_types=1);

require_once __DIR__ . '/api-client.php';

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    SSYtDlApiClient::sendJsonError(405, 'METHOD_NOT_ALLOWED', 'Only POST requests are allowed.');
    exit;
}

$allowedFormats = ['mp4', 'mkv', 'webm', 'mp3', 'm4a', 'wav', 'flac'];
$client = new SSYtDlApiClient();

$contentType = strtolower((string)($_SERVER['CONTENT_TYPE'] ?? ''));

// Path 1: Multipart authorized file upload (+ optional audio_file for muxing)
if (strpos($contentType, 'multipart/form-data') === 0) {
    $outputFormat = strtolower(trim((string)($_POST['output_format'] ?? '')));
    if (!in_array($outputFormat, $allowedFormats, true)) {
        SSYtDlApiClient::sendJsonError(400, 'FORMAT_NOT_AVAILABLE', 'Unsupported output format.');
        exit;
    }

    $authConfirmed = filter_var($_POST['authorization_confirmed'] ?? false, FILTER_VALIDATE_BOOLEAN);
    if (!$authConfirmed) {
        SSYtDlApiClient::sendJsonError(403, 'UNAUTHORIZED_CONTENT', 'Authorization confirmation is required.');
        exit;
    }

    if (!isset($_FILES['file']) || ($_FILES['file']['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK) {
        SSYtDlApiClient::sendJsonError(400, 'VALIDATION_ERROR', 'A valid media file upload is required.');
        exit;
    }

    $maxBytes = $client->getMaxUploadBytes();
    if ((int)($_FILES['file']['size'] ?? 0) > $maxBytes) {
        SSYtDlApiClient::sendJsonError(413, 'STORAGE_LIMIT_EXCEEDED', 'Uploaded file exceeds the maximum allowed size.');
        exit;
    }

    $fields = [
        'output_format' => $outputFormat,
        'authorization_confirmed' => 'true',
        'file' => new CURLFile(
            (string)$_FILES['file']['tmp_name'],
            (string)($_FILES['file']['type'] ?: 'application/octet-stream'),
            basename((string)$_FILES['file']['name'])
        ),
    ];

    if (isset($_FILES['audio_file']) && ($_FILES['audio_file']['error'] ?? UPLOAD_ERR_NO_FILE) === UPLOAD_ERR_OK) {
        if ((int)($_FILES['audio_file']['size'] ?? 0) > $maxBytes) {
            SSYtDlApiClient::sendJsonError(413, 'STORAGE_LIMIT_EXCEEDED', 'Uploaded audio file exceeds the maximum allowed size.');
            exit;
        }
        $fields['audio_file'] = new CURLFile(
            (string)$_FILES['audio_file']['tmp_name'],
            (string)($_FILES['audio_file']['type'] ?: 'application/octet-stream'),
            basename((string)$_FILES['audio_file']['name'])
        );
    }

    if (!empty($_POST['audio_bitrate_kbps'])) {
        $fields['audio_bitrate_kbps'] = (string)(int)$_POST['audio_bitrate_kbps'];
    }
    if (!empty($_POST['video_max_height'])) {
        $fields['video_max_height'] = (string)(int)$_POST['video_max_height'];
    }

    $result = $client->requestMultipart('/api/v1/media/jobs', $fields);
    SSYtDlApiClient::sendJson($result['status'], $result['body']);
    exit;
}

// Path 2: JSON payload referencing an approved-host direct media URL
$input = SSYtDlApiClient::readJsonInput();
if ($input === null) {
    SSYtDlApiClient::sendJsonError(400, 'VALIDATION_ERROR', 'Expected JSON body or multipart/form-data.');
    exit;
}

$outputFormat = strtolower(trim((string)($input['output_format'] ?? '')));
if (!in_array($outputFormat, $allowedFormats, true)) {
    SSYtDlApiClient::sendJsonError(400, 'FORMAT_NOT_AVAILABLE', 'Unsupported output format.');
    exit;
}

$sourceUrl = trim((string)($input['source_url'] ?? ''));
if ($sourceUrl === '' || !filter_var($sourceUrl, FILTER_VALIDATE_URL)) {
    SSYtDlApiClient::sendJsonError(400, 'INVALID_URL', 'A valid approved source URL is required.');
    exit;
}

$payload = [
    'source_url' => $sourceUrl,
    'output_format' => $outputFormat,
    'authorization_confirmed' => filter_var($input['authorization_confirmed'] ?? false, FILTER_VALIDATE_BOOLEAN),
];

if (!empty($input['audio_source_url'])) {
    $audioUrl = trim((string)$input['audio_source_url']);
    if (!filter_var($audioUrl, FILTER_VALIDATE_URL)) {
        SSYtDlApiClient::sendJsonError(400, 'INVALID_URL', 'Invalid audio source URL.');
        exit;
    }
    $payload['audio_source_url'] = $audioUrl;
}
if (isset($input['audio_bitrate_kbps'])) {
    $payload['audio_bitrate_kbps'] = (int)$input['audio_bitrate_kbps'];
}
if (isset($input['video_max_height'])) {
    $payload['video_max_height'] = (int)$input['video_max_height'];
}

$result = $client->requestJson('POST', '/api/v1/media/jobs', $payload);
SSYtDlApiClient::sendJson($result['status'], $result['body']);
