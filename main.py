import os
import json
import requests
import re
import logging
import hashlib
from pathlib import Path
from collections import defaultdict

SETTINGS_FILE = 'settings.json'
CHECKSUM_FILE = '.checksums.json'

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class YeahubParser:
    def __init__(self, settings_path):
        self.settings = self._load_json(settings_path)
        if not self.settings:
            raise ValueError("Не удалось загрузить или прочитать файл настроек.")

        self.output_path = self._resolve_output_path()
        self.questions_path = self.output_path / "Список вопросов"
        self.collections_path = self.output_path / "Коллекция"

        self.questions_path.mkdir(parents=True, exist_ok=True)
        self.collections_path.mkdir(parents=True, exist_ok=True)

        self.checksums_path = self.output_path / CHECKSUM_FILE
        self.checksums = self._load_json(self.checksums_path) or {}

    def _load_json(self, file_path):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            logging.warning(f"Файл {file_path} не найден или поврежден. {e}")
            return None

    def _resolve_output_path(self):
        path_str = self.settings.get('output_directory', '.')
        base_path = Path(path_str) if path_str not in ('/', '.', '') else Path.cwd()

        try:
            base_path.mkdir(parents=True, exist_ok=True)
            logging.info(f"Результаты будут сохранены в: {base_path.resolve()}")
            return base_path
        except PermissionError:
            logging.error(f"Ошибка доступа. Не удалось создать папку: {base_path.resolve()}")
            raise

    def _fetch_data(self, url, headers):
        try:
            logging.info(f"Запрашиваю данные с {url}...")
            response = requests.get(url, headers=headers)
            response.raise_for_status()
            logging.info("✅ Данные успешно получены.")
            return response.json()
        except requests.exceptions.RequestException as e:
            logging.error(f"❌ Ошибка при запросе данных: {e}")
            return None

    @staticmethod
    def _sanitize_filename(name):
        return re.sub(r'[\\/*?:"<>|]', "", name).strip()

    @staticmethod
    def _generate_checksum(content):
        return hashlib.sha256(content.encode('utf-8')).hexdigest()

    def _write_file_if_changed(self, file_path, content):
        new_checksum = self._generate_checksum(content)
        relative_path_str = str(file_path.relative_to(self.output_path))

        if self.checksums.get(relative_path_str) == new_checksum:
            logging.info(f"Файл '{relative_path_str}' не изменился. Пропускаю.")
            return False

        try:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(content)
            self.checksums[relative_path_str] = new_checksum
            logging.info(f"📝 Файл '{relative_path_str}' сохранен/обновлен.")
            return True
        except IOError as e:
            logging.error(f"Не удалось записать файл '{file_path}': {e}")
            return False

    def run(self):
        parsers_config = self.settings.get('parsers', {})

        if parsers_config.get('questions', {}).get('enabled'):
            self._process_questions(parsers_config['questions'])

        if parsers_config.get('collections', {}).get('enabled'):
            self._process_collections(parsers_config['collections'])

        with open(self.checksums_path, 'w', encoding='utf-8') as f:
            json.dump(self.checksums, f, indent=2, ensure_ascii=False)
        logging.info(f"🎉 Все операции завершены. Контрольные суммы сохранены в {self.checksums_path}.")

    def _process_questions(self, config):
        logging.info("--- Запуск парсера для 'Списка вопросов' ---")
        api_data = self._fetch_data(config['api_url'], self.settings['headers'])
        if not api_data or 'data' not in api_data:
            logging.error("Полученные данные по вопросам пусты или имеют неверный формат.")
            return

        questions = api_data['data']
        questions_by_skill = defaultdict(list)
        for q in questions:
            if q.get('questionSkills'):
                skill_title = self._sanitize_filename(q['questionSkills'][0]['title'])
                questions_by_skill[skill_title].append(q)

        logging.info(f"Начинаю обработку {len(questions)} вопросов в {len(questions_by_skill)} категориях.")

        for skill_title, skill_questions in questions_by_skill.items():
            skill_dir = self.questions_path / skill_title

            main_skill_data = skill_questions[0]['questionSkills'][0]
            info_file_content = self._format_moc_file(main_skill_data, skill_questions)
            self._write_file_if_changed(skill_dir / f"{skill_title}.md", info_file_content)

            for question in skill_questions:
                question_content = self._format_question_file(question, skill_title, config['fields_to_save'])
                q_title_sanitized = self._sanitize_filename(question['title'])
                self._write_file_if_changed(skill_dir / f"{q_title_sanitized}.md", question_content)

    def _process_collections(self, config):
        logging.info("--- Запуск парсера для 'Коллекций' ---")
        api_data = self._fetch_data(config['api_url'], self.settings['headers'])
        if not api_data or 'data' not in api_data:
            logging.error("Полученные данные по коллекциям пусты или имеют неверный формат.")
            return

        collections = api_data['data']
        logging.info(f"Начинаю обработку {len(collections)} коллекций.")

        for collection in collections:
            file_content = self._format_collection_file(collection, config['fields_to_save'])
            file_name = self._sanitize_filename(collection.get('title', f"collection_{collection.get('id')}"))
            file_path = self.collections_path / f"{file_name}.md"
            self._write_file_if_changed(file_path, file_content)

    @staticmethod
    def _get_nested_value(data, keys, default=''):
        temp = data
        for key in keys:
            if isinstance(temp, dict) and key in temp:
                temp = temp[key]
            else:
                return default
        return temp if temp is not None else default

    def _format_collection_file(self, item, fields):
        lines = []

        if fields.get('company_description'):
            company_desc = self._get_nested_value(item, ['company', 'description'], 'Нет данных')
            lines.append(f"> [!INFO] О компании\n> {company_desc}\n")

        if fields.get('data_description'):
            data_desc = item.get('description', 'Нет данных')
            lines.append(f"---\n\n> [!NOTE] Описание\n> {data_desc}\n")

        yaml_parts = []

        if fields.get('data_updatedAt'):
            yaml_parts.append(f"updated: {item.get('updatedAt', '')}")

        if fields.get('questionsCount'):
            yaml_parts.append(f"questionsCount: {item.get('questionsCount', 0)}")

        if fields.get('data_keywords') and item.get('keywords'):
            tags = ", ".join([f"{kw}" for kw in item['keywords']])
            yaml_parts.append(f"tags: [{tags}]")

        if fields.get('specializations_title') and item.get('specializations'):
            specs = ", ".join([f"{s.get('title', '')}" for s in item['specializations']])
            yaml_parts.append(f"specializations: {specs}")

        yaml_block = "---\n" + "\n".join(yaml_parts) + "\n---\n\n" if yaml_parts else ""

        return yaml_block + "\n".join(lines)

    def _format_moc_file(self, skill_data, questions_in_skill):
        title = skill_data.get('title', 'Без названия')
        specializations = ", ".join([f"{s['title']}" for s in skill_data.get('specializations', [])])
        question_links = "\n".join(
            [f"- [[{self._sanitize_filename(q['title'])}]]" for q in sorted(questions_in_skill, key=lambda x: x['title'])]
        )
        return f"""---
tags: [moc, index, {title.lower().replace(' ', '_')}]
specializations: {specializations}
updated: {skill_data.get('updatedAt', '')}
---
# {title}

> [!INFO] Описание
> {skill_data.get('description', 'Нет данных')}

---
## Вопросы по теме

{question_links}
"""

    def _format_question_file(self, question, skill_title, fields):
        yaml_parts = [f"id: {question.get('id', '')}"]
        if fields.get('keywords') and question.get('keywords'):
            tags = ", ".join(question['keywords'])
            yaml_parts.append(f"tags: [{tags}]")
        yaml_parts.append(f'aliases: ["{question.get("title", "")}"]')
        yaml_parts.append(f"created: {question.get('createdAt', '')}")
        yaml_parts.append(f"updated: {question.get('updatedAt', '')}")
        if fields.get('complexity'): yaml_parts.append(f"complexity: {question.get('complexity', '')}")
        if fields.get('rate'): yaml_parts.append(f"rate: {question.get('rate', '')}")
        yaml_parts.append(f"skill: {skill_title}")
        if fields.get('questionSpecializations') and question.get('questionSpecializations'):
            specs = ", ".join([f"{s['title']}" for s in question['questionSpecializations']])
            yaml_parts.append(f"specializations: {specs}")

        body_parts = [f"> [!QUESTION] ## {question.get('title', '')}\n"]
        if fields.get('description'):
            body_parts.append(f"> [!NOTE] Описание\n> {question.get('description', '')}\n")
        if fields.get('longAnswer'):
            body_parts.append(f"> [!SUCCESS] Ответ\n{question.get('longAnswer', '')}")

        return f"---\n" + "\n".join(yaml_parts) + f"\n---\n\n" + "\n".join(body_parts)


if __name__ == "__main__":
    try:
        parser = YeahubParser(SETTINGS_FILE)
        parser.run()
    except (ValueError, PermissionError) as e:
        logging.error(f"Критическая ошибка при инициализации: {e}")
