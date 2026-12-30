# 오늘밭 AI

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Vite와 React, TypeScript를 사용하고 MediaRecorder로 녹음한다.

## Users

의성군 농가와 베트남어를 쓰는 계절근로자가 밭에서 화면을 번갈아 쓴다. 장갑을 끼거나 글자 입력이 어려운 상황에도 작업 내용을 서로 전하고 확인한다.

## Product Purpose

말을 작업 행동으로 풀어 통역하고 위험 수치를 다시 확인한다. 대화를 마치면 양국어 작업노트를 남긴다. 작업 전에는 음성으로 필요한 일손을 요청한다.

## Capabilities and Constraints

웹은 녹음 파일을 설정한 FastAPI 서버로 보낸다. 백엔드의 현재 음성 합성에는 온라인 연결이 필요하다. 시연은 가상의 인력과 명시적인 예시를 쓴다. 실제 인력 배치는 범위 밖이다. 확인 상태는 브라우저에 남긴다.

## Evidence on Hand

서버의 네 가지 API 형식은 [요청 처리 코드](../app/main.py)와 [응답 스키마](../app/schemas.py)에서 확인할 수 있다.

## Accessibility & Inclusion

큰 녹음 버튼, 한눈에 읽히는 감지 값, 한국어와 베트남어 병기, 반복 듣기가 중요하다.
