from setuptools import setup, find_packages

setup(
    name="snowflake-api-ingester",
    version="0.1.0",
    description="Production-grade REST API to Snowflake ingestion framework",
    packages=find_packages(),
    python_requires=">=3.10",
    install_requires=[
        "requests>=2.31.0",
        "urllib3>=2.0.0",
        "pyyaml>=6.0",
        "snowflake-connector-python>=3.5.0",
        "cryptography>=41.0.0",
        "boto3>=1.34.0",
        "tenacity>=8.2.0",
        "jsonschema>=4.20.0",
        "python-dotenv>=1.0.0",
        "structlog>=23.2.0",
        "PyJWT>=2.8.0",
    ],
    extras_require={
        "airflow": ["apache-airflow>=2.8.0"],
        "dev": [
            "pytest>=7.4.0",
            "pytest-mock>=3.12.0",
            "responses>=0.24.0",
            "freezegun>=1.4.0",
            "black>=23.0.0",
            "flake8>=6.1.0",
            "mypy>=1.7.0",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
    ],
)
